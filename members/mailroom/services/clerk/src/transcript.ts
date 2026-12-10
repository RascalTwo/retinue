import { z } from "zod";

/**
 * The parts of a steno record clerk reads. Format: `members/steno/docs/DESIGN.md`.
 *
 * Deliberately no `speaker`: steno's speaker fields are wrong (the owner's call, 2026-08-18), so
 * clerk does not read them. `saidAtSeconds` is what makes attribution retrofittable later.
 */
export const StenoRecord = z.object({
  sha256: z.string().min(1),
  segments: z.array(
    z.object({
      start: z.number(),
      end: z.number(),
      text: z.string(),
      /** `[text, start, end]` per word, when the engine gave them. Sharper than the segment start. */
      words: z.array(z.tuple([z.string(), z.number(), z.number()])).optional(),
    }),
  ),
  capture: z
    .object({ remote: z.enum(["ok", "partial", "silent", "absent-track"]).optional() })
    .optional(),
});
export type StenoRecord = z.infer<typeof StenoRecord>;
export type Segment = StenoRecord["segments"][number];

/** Lower-cased words with punctuation gone, so a quote matches whatever the model did to commas. */
export function words(text: string): string[] {
  return (
    text
      .toLowerCase()
      .replaceAll("’", "'")
      .match(/[a-z0-9']+/g) ?? []
  );
}

/** Every word in the recording, each with the second it was said at. */
export interface Spoken {
  word: string;
  at: number;
}

export function spoken(segments: Segment[]): Spoken[] {
  return segments.flatMap((segment) =>
    segment.words === undefined
      ? words(segment.text).map((word) => ({ word, at: segment.start }))
      : segment.words.flatMap(([text, at]) => words(text).map((word) => ({ word, at }))),
  );
}

/** Transcript words skippable between two quoted ones: an "uh", an "um", a stutter. */
const SKIP = 3;
/** Share of a long quote's words that may be absent from the transcript: a tidied-in "just". */
const MISS_RATE = 0.15;
/** Quotes shorter than this must match word for word. */
const SHORT_QUOTE = 6;

function matchesAt(transcript: Spoken[], start: number, wanted: string[]): boolean {
  const allowed = wanted.length < SHORT_QUOTE ? 0 : Math.floor(wanted.length * MISS_RATE);
  const skip = wanted.length < SHORT_QUOTE ? 0 : SKIP;
  let at = start;
  let misses = 0;
  for (const word of wanted) {
    let step = 0;
    while (step <= skip && transcript[at + step]?.word !== word) step++;
    if (step <= skip) at += step + 1;
    else if (++misses > allowed) return false;
  }
  return true;
}

/**
 * Where a quote was said, found by locating its words in the transcript — or null if it is not
 * there, which makes the item an invention.
 *
 * This is the timestamp clerk posts, never the model's: on 2026-09-20 the model got quotes right
 * every time and timestamps wrong by a constant ~2,000s three times in 38. A quote said more than
 * once ("yeah, I'll do that") resolves to the occurrence inside the chunk it came from, if any.
 *
 * Not an exact match, because the model tidies what it quotes: on 2026-10-11, 4 of 41 real quotes
 * had dropped an "uh", collapsed "I I put it" or added a "just", and exact matching would have
 * thrown away a tenth of the real items as inventions. So the transcript may run up to
 * {@link SKIP} words ahead between two quoted words, and a long quote may carry a few words the
 * transcript does not ({@link MISS_RATE}). A short quote must match exactly, since a few common
 * words are found anywhere.
 */
export function resolveQuote(
  transcript: Spoken[],
  quote: string,
  within?: { from: number; to: number },
): number | null {
  const wanted = words(quote);
  if (wanted.length === 0) return null;
  let first: number | null = null;
  for (let i = 0; i < transcript.length; i++) {
    if (transcript[i]?.word !== wanted[0] || !matchesAt(transcript, i, wanted)) continue;
    const at = transcript[i]?.at ?? 0;
    if (within === undefined || (at >= within.from && at <= within.to)) return at;
    first ??= at;
  }
  return first;
}

/**
 * Splits the transcript into chunks of roughly `tokens` tokens (characters / 3, as the spike did).
 *
 * Chunk size is the recall dial: the model returns about the same number of items per call however
 * much it is handed, so a whole transcript in one call found 3 items where 1,200-token chunks found
 * 39 — and fabricated citations. Never one call for the whole thing.
 */
export function chunk(segments: Segment[], tokens: number): Segment[][] {
  const chunks: Segment[][] = [];
  let current: Segment[] = [];
  let size = 0;
  for (const segment of segments) {
    current.push(segment);
    size += Math.floor(segment.text.length / 3);
    if (size >= tokens) {
      chunks.push(current);
      current = [];
      size = 0;
    }
  }
  if (current.length > 0) chunks.push(current);
  return chunks;
}
