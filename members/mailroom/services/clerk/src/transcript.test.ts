import { describe, expect, test } from "vitest";
import { chunk, resolveQuote, type Segment, spoken } from "./transcript.ts";

const segments: Segment[] = [
  { start: 10, end: 14, text: " Okay, let's get started." },
  {
    start: 3690,
    end: 3696,
    text: " So I'll update the runbook by Friday.",
    words: [
      [" So", 3690.2, 3690.5],
      [" I'll", 3690.5, 3690.9],
      [" update", 3691.1, 3691.6],
      [" the", 3691.6, 3691.8],
      [" runbook", 3691.8, 3692.4],
      [" by", 3692.4, 3692.6],
      [" Friday.", 3692.6, 3693.0],
    ],
  },
  { start: 3700, end: 3702, text: " Yeah, I'll do that." },
  { start: 4000, end: 4002, text: " Yeah, I'll do that." },
];
const transcript = spoken(segments);

describe("resolveQuote", () => {
  test("Given a quote that is in the transcript, When resolved, Then it gets the second its first word was said", () => {
    expect(resolveQuote(transcript, "I'll update the runbook by Friday")).toBe(3690.5);
  });

  test("Given punctuation and case the model changed, When resolved, Then it still matches", () => {
    expect(resolveQuote(transcript, "so i’ll UPDATE the runbook, by friday!")).toBe(3690.2);
  });

  // The 2026-09-20 failure: real lines from 61:33 stamped 06:13. The model's number is never asked.
  test("Given a quote spanning two segments, When resolved, Then it is found across the boundary", () => {
    expect(resolveQuote(transcript, "by Friday. Yeah, I'll do that.")).toBe(3692.4);
  });

  test("Given a quote that appears nowhere, When resolved, Then it is null — an invented item", () => {
    expect(resolveQuote(transcript, "So, can everybody see my screen now")).toBeNull();
    expect(resolveQuote(transcript, "")).toBeNull();
  });

  // The four real misses from the 2026-10-11 re-measure: the model tidies what it quotes.
  test("Given a quote the model tidied, When resolved, Then fillers, stutters and a stray word do not lose it", () => {
    const said = spoken([
      {
        start: 5,
        end: 9,
        text: " So I usually put it, yeah. I I put it in the social media channel uh for sure.",
      },
      {
        start: 20,
        end: 26,
        text: " So uh if we could uh if stakeholders and such could be on the lookout for opportunities there.",
      },
      {
        start: 40,
        end: 44,
        text: " All right, I will stop sharing now and hand it off to Sam to talk about the roadmap.",
      },
    ]);
    expect(
      resolveQuote(said, "I usually put it, yeah. I put it in the social media channel for sure."),
    ).toBe(5);
    expect(
      resolveQuote(said, "So if we could if stakeholders and such could be on the lookout"),
    ).toBe(20);
    expect(resolveQuote(said, "I will stop sharing now and just hand it off to Sam")).toBe(40);
  });

  test("Given a quote that only resembles what was said, When resolved, Then it is still an invention", () => {
    const said = spoken([
      { start: 40, end: 44, text: " I will stop sharing now and hand it off to Sam." },
    ]);
    expect(resolveQuote(said, "I will keep sharing for now and then give it to Dana")).toBeNull();
    // Short quotes get no slack: three common words are found anywhere.
    expect(resolveQuote(said, "I will share")).toBeNull();
  });

  test("Given a quote said twice, When resolved within a chunk, Then the occurrence in that chunk wins", () => {
    expect(resolveQuote(transcript, "Yeah, I'll do that", { from: 3900, to: 4100 })).toBe(4000);
    expect(resolveQuote(transcript, "Yeah, I'll do that")).toBe(3700);
    // Not in the chunk at all: the first occurrence anywhere is still better than dropping it.
    expect(resolveQuote(transcript, "Yeah, I'll do that", { from: 0, to: 100 })).toBe(3700);
  });
});

describe("chunk", () => {
  test("Given a budget, When chunked, Then each chunk closes once it reaches it and nothing is lost", () => {
    const many: Segment[] = Array.from({ length: 10 }, (_, i) => ({
      start: i,
      end: i + 1,
      text: "x".repeat(30), // 10 tokens each at characters / 3
    }));
    const chunks = chunk(many, 25);
    expect(chunks.map((c) => c.length)).toEqual([3, 3, 3, 1]);
    expect(chunks.flat()).toEqual(many);
  });
});
