#!/usr/bin/env python3
"""lookout: watches a team's alert channels in Slack and hands every alert to one long-lived
Claude Code tab that diagnoses it (never fixes). Which workspace, channels and repos is in ~/.config/lookout/config.json. See README.md.

  python3 lookout.py watch   poll forever (the LaunchAgent runs this)
  python3 lookout.py once    one poll, then exit (for trying it by hand)
  python3 lookout.py status  print the state: channels, watched threads, anything waiting to be sent

Slack is read through the user's signed-in Slack tab in Chrome (browse execute), so it needs no Slack app."""
import json, os, re, shlex, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "shared"))
from herdr_session import find, herdr, messages, new_tab, ready, stale, transcript  # noqa: E402

LABEL = "lookout"
HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("LOOKOUT_CONFIG") or os.path.join(HOME, ".config", "lookout")
CFG = {}  # config.json, loaded by main()
STATE_DIR = os.path.join(HOME, ".agents", "state", LABEL)
STATE = os.path.join(STATE_DIR, "state.json")
INBOX = os.path.join(STATE_DIR, "inbox")
MEMORY = os.path.join(STATE_DIR, "memory")
BROWSE_SESSION = LABEL
CLAUDE = "claude --dangerously-skip-permissions --model opus --effort high"
MARK = "[lookout watcher]"  # starts every message the watcher types, so the idle close can tell them from yours
POLL = 30  # seconds between polls of every channel
THREAD_EVERY = 120  # seconds between checks of watched alert threads
QUIET = 24 * 3600  # stop watching a thread once nobody has replied for this long
DISCOVER_EVERY = 600  # seconds between refreshes of the channel list
FAIL_AFTER = 600  # seconds of failed polls before the session is told
MAX_MESSAGE = 20000  # characters typed into the tab; the full batch is always in the inbox file
EMPTY = {"channels": {}, "discovered": 0, "seen": {}, "threads": {}, "threads_checked": 0,
         "pending": [], "failing_since": None, "told_failing": False}


def load_config():
    """config.json from the config folder; stops with a message naming what is missing."""
    path = os.path.join(CONFIG_DIR, "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        sys.exit(f"lookout: no config at {path}; copy config.example.json there and fill it in")
    for key in ("slack_team", "slack_domain"):
        if not cfg.get(key):
            sys.exit(f'lookout: set "{key}" in {path}')
    if not (cfg.get("channel_prefixes") or cfg.get("channel_names")):
        sys.exit(f'lookout: set "channel_prefixes" and/or "channel_names" in {path}')
    return cfg


def role_file():
    """role.md plus this install's context (config.json's team and repos, then role-addendum.md), written to the state folder."""
    with open(os.path.join(HERE, "role.md"), encoding="utf-8") as f:
        text = f.read()
    ctx = [f"- Team: {CFG['team']}."] if CFG.get("team") else []
    if CFG.get("repos"):
        where = os.path.expanduser(CFG.get("repos_dir") or "")
        ctx.append(f"- Repos to look in: {', '.join(CFG['repos'])}" + (f", cloned under `{where}`." if where else "."))
    if CFG.get("github_org"):
        ctx.append(f"- Code host organization: `{CFG['github_org']}`.")
    text = text.replace("{{context}}", "\n".join(ctx) or "- (nothing configured)")
    try:
        with open(os.path.join(CONFIG_DIR, "role-addendum.md"), encoding="utf-8") as f:
            text += "\n\n## About this install\n\n" + f.read()
    except FileNotFoundError:
        pass
    path = os.path.join(STATE_DIR, "role.md")
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def log(**event):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, "log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **event}) + "\n")


def load():
    try:
        with open(STATE, encoding="utf-8") as f:
            return {**EMPTY, **json.load(f)}
    except FileNotFoundError:
        return json.loads(json.dumps(EMPTY))


def save(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(STATE + ".tmp", STATE)


# --- Slack, through the browser ------------------------------------------------------------------

def browse(args):
    """Run slack.js in the Slack tab; its result, or raises RuntimeError."""
    with open(os.path.join(HERE, "slack.js"), encoding="utf-8") as f:
        js = f.read().replace("__ARGS__", json.dumps(args))
    for attempt in (1, 2):
        out = subprocess.run(["browse", "execute", "-s", BROWSE_SESSION, "--timeout-ms", "120000", js],
                             capture_output=True, text=True, encoding="utf-8", timeout=180)
        m = re.search(r"<<<(.*?)>>>", out.stdout, re.S)
        if m:
            result = json.loads(m.group(1))
            if "error" in result:
                raise RuntimeError(result["error"])
            return result
        if attempt == 1:  # the session's tab was closed, or the session never existed: make it and try once more
            subprocess.run(["browse", "session", "delete", BROWSE_SESSION], capture_output=True, timeout=60)
            subprocess.run(["browse", "session", "new", BROWSE_SESSION], capture_output=True, timeout=60)
    raise RuntimeError("browse: " + (out.stderr or out.stdout).strip()[-300:])


def link(channel, ts, thread_ts=None):
    url = f"https://{CFG['slack_domain']}.slack.com/archives/{channel}/p{ts.replace('.', '')}"
    return url + (f"?thread_ts={thread_ts}&cid={channel}" if thread_ts and thread_ts != ts else "")


def poll(state, now):
    """One read of Slack. Updates state and returns the new items, oldest first."""
    discover = now - state["discovered"] >= DISCOVER_EVERY or not state["channels"]
    threads_due = now - state["threads_checked"] >= THREAD_EVERY
    threads = [{"c": k.split("|")[0], "ts": k.split("|")[1], "oldest": t["seen"]} for k, t in state["threads"].items()] if threads_due else []
    result = browse({"team": CFG["slack_team"], "prefixes": CFG.get("channel_prefixes", []), "names": CFG.get("channel_names", []), "discover": discover, "history": dict(state["seen"]), "threads": threads})
    if discover:
        state["channels"], state["discovered"] = result["channels"], now
        for c in state["channels"]:
            state["seen"].setdefault(c, f"{now:.6f}")  # a channel seen for the first time starts from now, not its history
        state["seen"] = {c: ts for c, ts in state["seen"].items() if c in state["channels"]}
    if threads_due:
        state["threads_checked"] = now
    names = result.get("names", {})
    found = []
    for c, items in result["history"].items():
        for m in items:
            state["seen"][c] = max(state["seen"][c], m["ts"])
            if m["thread_ts"] and m["thread_ts"] != m["ts"]:
                continue  # a reply broadcast to the channel: the thread watch picks it up
            state["threads"][f"{c}|{m['ts']}"] = {"seen": m["ts"], "active": now}
            found.append({**m, "kind": "alert"})
    for key, items in result.get("replies", {}).items():
        t = state["threads"].get(key)
        for m in items:
            if t:
                t["seen"], t["active"] = max(t["seen"], m["ts"]), now
            found.append({**m, "kind": "reply"})
    state["threads"] = {k: t for k, t in state["threads"].items() if now - t["active"] < QUIET}
    for m in found:
        m["channel_name"] = state["channels"].get(m["channel"], m["channel"])
        m["link"] = link(m["channel"], m["ts"], m["thread_ts"])
        if not m["from"] and m["user"]:
            m["from"] = names.get(m["user"], m["user"])
    return sorted(found, key=lambda m: m["ts"])


# --- the triage session --------------------------------------------------------------------------

def session():
    """The lookout's agent, opened if none is running."""
    agent = find(LABEL)
    if agent:
        return agent
    os.makedirs(MEMORY, exist_ok=True)
    if not os.path.exists(os.path.join(MEMORY, "config")):
        subprocess.run([os.path.join(HOME, ".optmem", "memo"), "init"], env={**os.environ, "MEMORY_DIR": MEMORY}, check=True, capture_output=True)
    pane = new_tab(LABEL, LABEL, HOME)
    herdr("pane", "run", pane, f"MEMORY_DIR={shlex.quote(MEMORY)} {CLAUDE} --append-system-prompt-file {shlex.quote(role_file())}")
    agent = ready(pane)
    if not agent:
        raise RuntimeError(f"the lookout in pane {pane} didn't become ready in 90 s")
    log(event="opened", pane=pane)
    return agent


def say(text):
    agent = session()
    herdr("agent", "prompt", agent["pane_id"], text)  # rejected while it waits on a prompt in its terminal: the caller keeps the batch
    log(event="sent", pane=agent["pane_id"], chars=len(text))


def when(ts):
    return time.strftime("%a %Y-%m-%d %H:%M %Z", time.localtime(float(ts)))


def describe(m):
    head = (f"## New alert · #{m['channel_name']} · {when(m['ts'])}" if m["kind"] == "alert"
            else f"## Reply in an alert thread · #{m['channel_name']} · {when(m['ts'])}")
    body = "\n\n".join(x for x in [m["text"], *m["attachments"], *m["files"]] if x.strip()) or "(no text)"
    return f"{head}\n{m['link']}\nFrom: {m['from'] or 'unknown'}\n\n{body}"


def batch_message(items, path):
    alerts, replies = sum(m["kind"] == "alert" for m in items), sum(m["kind"] == "reply" for m in items)
    counts = ", ".join(x for x in [f"{alerts} new alert{'s' * (alerts != 1)}" if alerts else "",
                                   f"{replies} thread repl{'ies' if replies != 1 else 'y'}" if replies else ""] if x)
    text = f"{MARK} {counts} from Slack. Every message in full: {path}\n\n" + "\n\n".join(describe(m) for m in items)
    if len(text) > MAX_MESSAGE:
        text = text[:MAX_MESSAGE] + f"\n\n…cut at {MAX_MESSAGE} characters; read the rest in {path}"
    return text


def deliver(state):
    if not state["pending"]:
        return
    os.makedirs(INBOX, exist_ok=True)
    path = os.path.join(INBOX, time.strftime("%Y%m%d-%H%M%S") + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state["pending"], f, indent=1)
    say(batch_message(state["pending"], path))
    state["pending"] = []


def close_if_idle(now):
    """Close the tab after 55 idle minutes, but only when you spoke after its latest alert."""
    agent = find(LABEL)
    path = agent and transcript(agent)
    if not path:
        return
    said = messages(path, "user")
    if said and not said[-1][1].startswith(MARK) and stale(agent, os.path.getmtime(path), now):
        herdr("tab", "close", agent["tab_id"])
        log(event="closed", pane=agent["pane_id"])


# --- the loop ------------------------------------------------------------------------------------

def tick(state, now):
    try:
        state["pending"] += poll(state, now)
        recovered, state["failing_since"], state["told_failing"] = state["told_failing"], None, False
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
        log(error=str(e)[:300], where="slack")
        state["failing_since"] = state["failing_since"] or now
        recovered = False
        if now - state["failing_since"] >= FAIL_AFTER and not state["told_failing"]:
            try:
                say(f"{MARK} I can't read Slack, and haven't since {when(state['failing_since'])}: {str(e)[:300]}\n\n"
                    "Usually Chrome is closed or Slack is signed out there. Nothing to investigate: tell the person when they "
                    "come back, and that alerts will arrive once it's fixed.")
                state["told_failing"] = True
            except RuntimeError as e2:
                log(error=str(e2)[:300], where="tell failing")
    if recovered:
        try:
            say(f"{MARK} Reading Slack again. Anything missed while it was down follows as normal alerts.")
        except RuntimeError as e:
            log(error=str(e)[:300], where="tell recovered")
    try:
        deliver(state)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        log(error=str(e)[:300], where="deliver", waiting=len(state["pending"]))  # kept; the next tick tries again
    try:
        close_if_idle(now)
    except (RuntimeError, OSError) as e:
        log(error=str(e)[:300], where="close")
    save(state)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd in ("watch", "once", "status"):
        CFG.update(load_config())
    if cmd == "watch":
        log(event="watching")
        while True:
            tick(load(), time.time())
            time.sleep(POLL)
    elif cmd == "once":
        tick(load(), time.time())
        print(json.dumps({k: v for k, v in load().items() if k != "channels"}, indent=1)[:3000])
    elif cmd == "status":
        s = load()
        print(json.dumps({"channels": sorted(s["channels"].values()), "watched_threads": len(s["threads"]),
                          "waiting_to_send": len(s["pending"]), "failing_since": s["failing_since"]}, indent=1))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
