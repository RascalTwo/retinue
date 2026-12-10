// Runs inside the signed-in Slack tab (browse execute). Reads only; returns between <<< >>> as JSON.
// Inputs: A = { team, prefixes, names, discover, history: {channel: oldestTs}, threads: [{c, ts, oldest}] }
const A = __ARGS__;
if (!page.url().startsWith("https://app.slack.com/client/")) {
  await page.goto("https://app.slack.com/client/" + A.team, { timeout: 30000 });
  await page.waitForTimeout(4000);
}
const out = await page.evaluate(async (A) => {
  const team = (JSON.parse(localStorage.getItem("localConfig_v2") || "{}").teams || {})[A.team];
  if (!team) return { error: "signed out: no Slack session for " + A.team + " in this tab" };
  const slack = async (method, params) => {
    const r = await (await fetch("/api/" + method, { method: "POST", body: new URLSearchParams({ token: team.token, ...params }), credentials: "include" })).json();
    if (!r.ok) throw new Error(method + ": " + r.error);
    return r;
  };
  const SKIP = new Set(["channel_join", "channel_leave", "channel_topic", "channel_purpose", "channel_name", "pinned_item", "bot_add", "bot_remove"]);
  const shape = (m, c) => ({
    channel: c, ts: m.ts, thread_ts: m.thread_ts || null, subtype: m.subtype || null, user: m.user || null,
    from: m.username || (m.bot_profile || {}).name || ((m.files || [])[0]?.from || [])[0]?.name || null,
    text: m.text || "",
    attachments: (m.attachments || []).map((a) => [a.title, a.text || a.fallback].filter(Boolean).join("\n")),
    files: (m.files || []).map((f) => [f.subject || f.title || f.name, (f.plain_text || f.preview_plain_text || "").slice(0, 8000)].filter(Boolean).join("\n")),
  });
  try {
    const res = { history: {}, replies: {}, names: {} };
    if (A.discover) {
      res.channels = {};
      let cursor = "";
      do {
        const r = await slack("users.conversations", { types: "public_channel,private_channel", exclude_archived: "true", limit: "1000", cursor });
        for (const c of r.channels) if (A.prefixes.some((p) => c.name.startsWith(p)) || A.names.includes(c.name)) res.channels[c.id] = c.name;
        cursor = (r.response_metadata || {}).next_cursor || "";
      } while (cursor);
    }
    for (const [c, oldest] of Object.entries(A.history)) {
      const r = await slack("conversations.history", { channel: c, oldest, limit: "200" });
      res.history[c] = r.messages.filter((m) => !SKIP.has(m.subtype) && m.ts > oldest).map((m) => shape(m, c)).reverse();
    }
    for (const t of A.threads) {
      const r = await slack("conversations.replies", { channel: t.c, ts: t.ts, oldest: t.oldest, limit: "200" });
      res.replies[t.c + "|" + t.ts] = r.messages.filter((m) => m.ts !== t.ts && m.ts > t.oldest && !SKIP.has(m.subtype)).map((m) => shape(m, t.c));
    }
    const ids = new Set([...Object.values(res.history), ...Object.values(res.replies)].flat().filter((m) => !m.from && m.user).map((m) => m.user));
    for (const id of ids) {
      try { const u = (await slack("users.info", { user: id })).user; res.names[id] = u.real_name || u.name; } catch { /* name stays an id */ }
    }
    return res;
  } catch (e) {
    return { error: String(e.message || e) };
  }
}, A);
return "<<<" + JSON.stringify(out) + ">>>";
