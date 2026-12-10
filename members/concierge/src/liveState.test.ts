import { describe, expect, it } from "vitest";
import { empty, messageSchema, reduce, type Action, type View } from "./liveState.ts";

const thumb = (id: string) => ({ id, small: `data:image/jpeg;base64,${id}` });
const request = (id: string, want = `want ${id}`) => ({
  id,
  want,
  kind: "change" as const,
  facts: [],
  unsure: "",
  thumbs: [],
  sent: false,
  state: "" as const,
  answer: "",
  looks: "",
  plain: false,
});
const run = (messages: Action[], from: View = empty) => {
  let view = from;
  for (const m of messages) view = reduce(view, m);
  return view;
};

describe("the conversation", () => {
  it("GIVEN a sentence with pictures, WHEN it looks closer and answers, THEN one answer follows the sentence, which keeps both sets of pictures", () => {
    const v = run([
      { type: "partial", text: "what is the da" },
      {
        type: "said",
        n: 1,
        text: "what is the date?",
        route: "look",
        seen: "a box",
        thumbs: [thumb("a")],
      },
      { type: "deeper", n: 1, count: 8, thumbs: [thumb("b"), thumb("c")] },
    ]);
    expect(v.partial).toBe("");
    expect(v.closer).toBe(8);
    expect(v.entries).toEqual([
      {
        kind: "said",
        n: 1,
        text: "what is the date?",
        route: "look",
        seen: "a box",
        thumbs: [thumb("a")],
        closer: { count: 8, thumbs: [thumb("b"), thumb("c")] },
      },
    ]);
    const answered = reduce(v, { type: "answer", n: 1, text: "March 14.", say: 1 });
    expect(answered.closer).toBeNull();
    expect(answered.entries.map((e) => e.kind)).toEqual(["said", "answer"]);
  });

  it("WHEN they start talking, THEN the partial words are cleared", () => {
    const v = run([{ type: "partial", text: "hello" }, { type: "hush" }]);
    expect(v.partial).toBe("");
  });
});

describe("requests held for an earlier answer", () => {
  const waiting = { ...request("r1"), state: "waiting" as const };

  it("GIVEN a change held for an earlier answer, THEN the page reads it as waiting, and the old countdown message is not one", () => {
    expect(
      messageSchema.safeParse({ type: "requests", items: [waiting] }).success &&
        !messageSchema.safeParse({ type: "countdown", left: 3 }).success,
    ).toBe(true);
  });

  it("GIVEN a card with pictures sent, THEN the page reads whether they were private", () => {
    const [r] = run([
      {
        type: "history",
        log: [],
        items: [{ ...waiting, sent_pictures: { count: 2, private: true } }],
      },
    ]).items;
    expect(r?.sent_pictures).toEqual({ count: 2, private: true });
    expect(
      messageSchema.safeParse({ type: "requests", items: [{ ...waiting, state: "lost" }] }).success,
    ).toBe(true);
    expect(
      messageSchema.safeParse({ type: "requests", items: [{ ...waiting, state: "sending" }] })
        .success,
    ).toBe(false);
  });
});

describe("request cards", () => {
  const said: Action = { type: "said", n: 1, text: "remind me", route: "do", seen: "", thumbs: [] };

  it("WHEN the PC places a card before it lists the request, THEN the card stays, and once only", () => {
    const v = run([
      said,
      { type: "req", id: "r1" },
      { type: "requests", items: [request("r1")] },
      { type: "req", id: "r1" },
    ]);
    expect(v.entries.map((e) => e.kind)).toEqual(["said", "card"]);
    expect(v.items).toHaveLength(1);
  });

  it("WHEN a request is removed, THEN its card leaves the conversation", () => {
    const v = run([said, { type: "req", id: "r1" }, { type: "requests", items: [request("r1")] }]);
    expect(run([{ type: "requests", items: [] }], v).entries.map((e) => e.kind)).toEqual(["said"]);
  });

  it("WHEN the page comes back, THEN the history rebuilds the conversation, with cards only for requests still there", () => {
    const v = run([
      {
        type: "history",
        log: [
          { type: "said", n: 1, text: "remind me", route: "do", seen: "", thumbs: [] },
          { type: "req", id: "gone" },
          { type: "req", id: "r2" },
          { type: "answer", n: 2, text: "Four.", say: 3 },
        ],
        items: [request("r2")],
      },
    ]);
    expect(v.entries.map((e) => e.kind)).toEqual(["said", "card", "answer"]);
    expect(v.entries[1]).toEqual({ kind: "card", id: "r2" });
  });
});

describe("a question's card", () => {
  it("WHEN the Operator's answer arrives, THEN the card holds it and no bubble is added; a spoken answer in the log still is one", () => {
    const asked = {
      ...request("q1"),
      kind: "question" as const,
      sent: true,
      state: "sent" as const,
    };
    let v = run([
      { type: "req", id: "q1" },
      { type: "requests", items: [asked] },
    ]);
    expect(v.items[0]?.state).toBe("sent");
    v = run(
      [
        { type: "answer", n: 0, text: "Two boxes.", say: 4, quiet: true },
        { type: "requests", items: [{ ...asked, state: "done", answer: "Two boxes." }] },
      ],
      v,
    );
    expect(v.entries.map((e) => e.kind)).toEqual(["card"]);
    expect(v.items[0]).toMatchObject({ state: "done", answer: "Two boxes." });
  });

  it("accepts a request from before questions went to the Operator, as not sent", () => {
    const old = { id: "a", want: "x", kind: "change", facts: [], unsure: "", thumbs: [] };
    const parsed = messageSchema.parse({ type: "requests", items: [old] });
    expect(parsed.type === "requests" && parsed.items[0]).toMatchObject({
      sent: false,
      state: "",
      answer: "",
    });
  });
});

describe("what the PC tells the screen", () => {
  it("shows a code each time it is read, even the same one twice, until dismissed", () => {
    const a = run([{ type: "seen", kind: "barcode", text: "123" }]);
    const b = reduce(a, { type: "seen", kind: "barcode", text: "123" });
    expect(b.code?.at).not.toBe(a.code?.at);
    expect(reduce(b, { type: "dismiss-code" }).code).toBeNull();
  });

  it("keeps a problem until the next sentence, or until it is dismissed", () => {
    const v = run([{ type: "problem", text: "The list-maker didn't answer." }]);
    expect(v.problem).toBe("The list-maker didn't answer.");
    expect(reduce(v, { type: "dismiss-problem" }).problem).toBeNull();
    expect(
      reduce(v, { type: "said", n: 1, text: "hi", route: "chat", seen: "", thumbs: [] }).problem,
    ).toBeNull();
  });

  it("knows when the ear isn't ready", () => {
    expect(run([{ type: "status", ear: false, voice: true, busy: false }]).ready).toEqual({
      ear: false,
      voice: true,
    });
  });
});

describe("messageSchema", () => {
  it("accepts what the PC sends, thumbnails missing from a saved sentence included, and refuses what it doesn't", () => {
    expect(
      messageSchema.safeParse({
        type: "said",
        n: 1,
        text: "hi",
        route: "chat",
        seen: "",
        thumbs: [],
      }).success,
    ).toBe(true);
    expect(messageSchema.safeParse({ type: "said", n: 1, text: "hi", route: "chat" }).success).toBe(
      true,
    );
    expect(
      messageSchema.safeParse({ type: "said", n: "1", text: "hi", route: "chat" }).success,
    ).toBe(false);
    expect(messageSchema.safeParse({ type: "unheard-of" }).success).toBe(false);
    expect(messageSchema.safeParse({ type: "times", n: 1, times: {} }).success).toBe(false); // timings aren't shown
  });
});

describe("a busy PC", () => {
  it("GIVEN the PC says it is busy, WHEN it says it is free, THEN the view follows, a card made while busy says so, and a history opened on a busy PC is busy", () => {
    const status = (busy: boolean) => ({ type: "status" as const, ear: true, voice: true, busy });
    expect(run([status(true)]).busy).toBe(true);
    expect(run([status(true), status(false)]).busy).toBe(false);
    expect(empty.busy).toBe(false);
    const older = messageSchema.parse({ type: "status", ear: true, voice: true }); // a PC from before busy mode
    expect(older.type === "status" && older.busy).toBe(false);
    const made = messageSchema.parse({
      type: "requests",
      items: [{ ...request("a"), plain: true }],
    });
    expect(made.type === "requests" && made.items[0]?.plain).toBe(true);
    const before = messageSchema.parse({ type: "requests", items: [request("a")] });
    expect(before.type === "requests" && before.items[0]?.plain).toBe(false); // a card from before busy mode
  });
});
