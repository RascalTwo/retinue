import type { ActionItem, ItemUpdate, MeetingEntry } from "@r2/contracts";
import { describe, expect, test } from "vitest";
import { clock, renderMeeting } from "./compose.ts";

function item(overrides: Partial<ActionItem> = {}): ActionItem {
  return {
    action: "Send Chad the sequence diagram",
    kind: "commitment",
    accountable: null,
    accountableInferred: false,
    selfAssigned: true,
    due: "before Friday",
    saidAtSeconds: 767,
    quote: "I'll get that diagram over to Chad before Friday.",
    updates: [],
    ...overrides,
  };
}

function update(overrides: Partial<ItemUpdate> = {}): ItemUpdate {
  return {
    change: "called-off",
    note: "The runbook update is no longer needed",
    accountable: null,
    due: null,
    saidAtSeconds: 14710,
    quote: "yeah let's not bother with the runbook, it's getting replaced",
    ...overrides,
  };
}

function meeting(overrides: Partial<MeetingEntry["meeting"]> = {}): MeetingEntry {
  return {
    id: "0199f1a0-0000-7000-8000-0000000000c1",
    type: "meeting",
    receivedAt: "2026-10-08T19:31:00.000Z",
    meeting: {
      machine: "my-mac",
      path: "Users/me/Movies/2026-10-08 13-00-08.mkv.json",
      sha256: "abc",
      title: "AI pod sprint demo",
      meetings: [],
      startedAt: "2026-10-08 13:00",
      durationSeconds: 4620,
      callAudio: "ok",
      items: [item()],
      unlinked: [],
      ...overrides,
    },
  };
}

describe("renderMeeting", () => {
  test("Given one self-assigned item, When rendered, Then it carries the action, who, when due, the whole quote and its time", () => {
    expect(renderMeeting(meeting())).toEqual([
      [
        "📝 **AI pod sprint demo** · 2026-10-08 13:00 · 77 min · 1 item",
        "☐ **Send Chad the sequence diagram** — the speaker, before Friday",
        "> “I'll get that diagram over to Chad before Friday.” @ 12:47",
      ].join("\n"),
    ]);
  });

  test("Given no items, When rendered, Then it still says so — that post is the liveness signal", () => {
    expect(renderMeeting(meeting({ items: [] }))).toEqual([
      "📝 **AI pod sprint demo** · 2026-10-08 13:00 · 77 min · no action items found",
    ]);
  });

  test("Given only the mic was heard, When rendered, Then it says one side only", () => {
    for (const callAudio of ["silent", "partial"] as const) {
      expect(renderMeeting(meeting({ callAudio, items: [] }))[0]).toContain(
        "\n⚠️ call audio missing: one side only",
      );
    }
    // No capture check at all is unknown, not bad.
    expect(renderMeeting(meeting({ callAudio: null, items: [] }))[0]).not.toContain("one side");
  });

  test("Given no title and no start time, When rendered, Then the file name stands in", () => {
    expect(renderMeeting(meeting({ title: null, startedAt: null, items: [] }))).toEqual([
      "📝 **2026-10-08 13-00-08.mkv.json** · 77 min · no action items found",
    ]);
  });

  test("Given a named performer and items out of order, When rendered, Then they read in time order with the name", () => {
    const [text] = renderMeeting(
      meeting({
        items: [
          item({ action: "Second", saidAtSeconds: 3900 }),
          item({
            action: "First",
            accountable: "Chad",
            selfAssigned: false,
            due: null,
            saidAtSeconds: 5,
          }),
        ],
      }),
    );
    expect(text).toContain(
      "☐ **First** — Chad\n> “I'll get that diagram over to Chad before Friday.” @ 00:05",
    );
    expect(text?.indexOf("First")).toBeLessThan(text?.indexOf("Second") ?? 0);
    expect(text).toContain("@ 1:05:00");
  });

  test("Given more than fits in one message, When rendered, Then it splits at the limit, header once, no item torn, nothing cut", () => {
    const items = Array.from({ length: 30 }, (_, i) =>
      item({ action: `Item ${String(i).padStart(2, "0")}`, saidAtSeconds: i * 100 }),
    );
    const messages = renderMeeting(meeting({ items }), 500);

    expect(messages.length).toBeGreaterThan(1);
    for (const message of messages) expect(message.length).toBeLessThanOrEqual(500);
    expect(messages.filter((m) => m.includes("📝"))).toHaveLength(1);
    expect(messages[0]?.startsWith("📝")).toBe(true);
    const all = messages.join("\n");
    for (let i = 0; i < 30; i++) {
      expect(all).toContain(
        `☐ **Item ${String(i).padStart(2, "0")}** — the speaker, before Friday\n> “`,
      );
    }
    expect(all.indexOf("Item 00")).toBeLessThan(all.indexOf("Item 29"));
  });

  test("Given one quote longer than a whole message, When rendered, Then it spans messages rather than losing its end", () => {
    const quote = `${"word ".repeat(150)}THE END`;
    const messages = renderMeeting(meeting({ items: [item({ quote })] }), 300);
    for (const message of messages) expect(message.length).toBeLessThanOrEqual(300);
    expect(messages.join("")).toContain("THE END");
  });

  test("Given an item called off hours later, When rendered, Then it stays open, with the call-off as a hint under it, both quotes in time order", () => {
    const [text] = renderMeeting(
      meeting({
        items: [
          item({
            action: "Update the runbook",
            due: null,
            saidAtSeconds: 760,
            quote: "So I'll update the runbook after this.",
            updates: [update()],
          }),
        ],
      }),
    );
    expect(text).toContain(
      [
        "☐ **Update the runbook** — the speaker",
        "> “So I'll update the runbook after this.” @ 12:40",
        "> ↳ possibly called off: “yeah let's not bother with the runbook, it's getting replaced” @ 4:05:10",
      ].join("\n"),
    );
  });

  test("Given an owner from context, a moved deadline and a done remark, When rendered, Then each reads as such", () => {
    const [text] = renderMeeting(
      meeting({
        items: [
          item({
            action: "Send Dana the cost estimate",
            accountable: "Chad",
            accountableInferred: true,
            selfAssigned: true,
            due: "Thursday",
            saidAtSeconds: 2882,
            updates: [
              update({ change: "detail", saidAtSeconds: 18620, quote: "include the GPU hours" }),
              update({
                change: "moved",
                due: "Thursday",
                saidAtSeconds: 9115,
                quote: "Thursday is fine",
              }),
            ],
          }),
          item({
            action: "Book the room",
            saidAtSeconds: 3000,
            due: null,
            updates: [update({ change: "done", saidAtSeconds: 3600, quote: "the room's booked" })],
          }),
        ],
      }),
    );
    expect(text).toContain("☐ **Send Dana the cost estimate** — Chad (likely), Thursday\n");
    // Updates read in the order they were said, not the order they were linked.
    expect(text).toContain(
      "> ↳ moved to Thursday: “Thursday is fine” @ 2:31:55\n> ↳ detail: “include the GPU hours” @ 5:10:20",
    );
    // A "done" remark never marks the item: the link can be wrong, so a human judges it.
    expect(text).toContain(
      "☐ **Book the room** — the speaker\n> “I'll get that diagram over to Chad before Friday.” @ 50:00\n> ↳ possibly done: “the room's booked” @ 1:00:00",
    );
  });

  test("Given an update tied to no item, When rendered, Then it still posts, after the items", () => {
    const [text] = renderMeeting(meeting({ unlinked: [update({ saidAtSeconds: 61 })] }));
    expect(text).toContain(
      "Also said, not tied to an item above:\n↳ possibly called off: “yeah let's not bother with the runbook, it's getting replaced” @ 01:01",
    );
    expect(text?.indexOf("Also said")).toBeGreaterThan(text?.indexOf("☐") ?? 0);
  });

  test("Given an item with many updates near the limit, When split, Then an item and its updates stay in one message", () => {
    const updates = Array.from({ length: 4 }, (_, i) => update({ saidAtSeconds: 5000 + i }));
    const items = Array.from({ length: 6 }, (_, i) =>
      item({ action: `Item ${String(i)}`, saidAtSeconds: i * 100, updates }),
    );
    const messages = renderMeeting(meeting({ items }), 600);
    expect(messages.length).toBeGreaterThan(1);
    for (const message of messages) {
      expect(message.length).toBeLessThanOrEqual(600);
      for (const line of message.split("\n").filter((l) => l.startsWith("☐"))) {
        expect(message.slice(message.indexOf(line)).split("↳").length - 1).toBeGreaterThanOrEqual(
          4,
        );
      }
    }
  });

  test("clock reads like a video player", () => {
    expect(clock(0)).toBe("00:00");
    expect(clock(767.9)).toBe("12:47");
    expect(clock(3600)).toBe("1:00:00");
  });
});
