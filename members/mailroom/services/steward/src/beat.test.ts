import { describe, expect, test } from "vitest";
import { beatFor } from "./beat.ts";

/**
 * Dates here are deliberately written without a `Z`, so they are local time — the same clock the
 * expressions are read in. A test pinned to UTC would pass in Chicago and fail in Kolkata.
 */
const at = (iso: string): Date => new Date(iso);

describe("beatFor", () => {
  test("Given no schedule is configured, When the mailbox was polled a moment ago, Then it is due anyway", () => {
    const beat = beatFor(undefined, "a mailbox");

    expect(beat.due(at("2026-08-09T09:00:00"), at("2026-08-09T09:00:01"))).toBe(true);
  });

  test("Given an hourly schedule, When half an hour has passed, Then the mailbox is not due", () => {
    const beat = beatFor("0 * * * *", "a mailbox");

    expect(beat.due(at("2026-08-09T09:00:00"), at("2026-08-09T09:30:00"))).toBe(false);
  });

  test("Given an hourly schedule, When the hour has come round, Then the mailbox is due", () => {
    const beat = beatFor("0 * * * *", "a mailbox");

    expect(beat.due(at("2026-08-09T09:00:00"), at("2026-08-09T10:00:00"))).toBe(true);
  });

  test("Given a two-hourly schedule, When only one hour has passed, Then the mailbox is not due", () => {
    const beat = beatFor("0 */2 * * *", "a mailbox");

    expect(beat.due(at("2026-08-09T08:00:00"), at("2026-08-09T09:00:00"))).toBe(false);
    expect(beat.due(at("2026-08-09T08:00:00"), at("2026-08-09T10:00:00"))).toBe(true);
  });

  test("Given a schedule of seven in the morning, When the mailbox was read at seven, Then it waits for tomorrow rather than for twenty-four hours", () => {
    const beat = beatFor("0 7 * * *", "a mailbox");

    expect(beat.due(at("2026-08-09T07:00:00"), at("2026-08-09T23:59:00"))).toBe(false);
    expect(beat.due(at("2026-08-09T07:00:00"), at("2026-08-10T07:00:00"))).toBe(true);
  });

  // The service is restarted by every log rotation, and the laptop is shut most nights. A daily
  // mailbox polled at an awkward hour must still be read the next morning, not twenty-four hours
  // after whenever the process last came up.
  test("Given a daily schedule, When the mailbox was polled at an odd hour, Then it is due at the next scheduled time and not a day later", () => {
    const beat = beatFor("0 7 * * *", "a mailbox");

    expect(beat.due(at("2026-08-09T14:20:00"), at("2026-08-10T07:00:00"))).toBe(true);
  });

  test("Given the process was off for three days, When it comes back, Then the mailbox is due once", () => {
    const beat = beatFor("0 7 * * *", "a mailbox");

    expect(beat.due(at("2026-08-06T07:00:00"), at("2026-08-09T09:00:00"))).toBe(true);
    // And having taken its turn, it waits for the next seven rather than working through the ones
    // it missed — three days shut is not three cycles' worth of catching up.
    expect(beat.due(at("2026-08-09T09:00:00"), at("2026-08-09T12:00:00"))).toBe(false);
  });

  test("Given an unreadable expression, When the beat is built, Then it refuses at once and names the mailbox", () => {
    expect(() => beatFor("every tuesday-ish", "the mailbox in slot 4")).toThrow(
      /the mailbox in slot 4/,
    );
  });

  // The dangerous one. A schedule that parses but never fires would leave the mailbox unread
  // forever with nothing in the log to say so.
  test("Given a schedule naming a date that never arrives, When the beat is built, Then it refuses rather than silently never firing", () => {
    expect(() => beatFor("0 0 30 2 *", "the mailbox in slot 4")).toThrow(/never comes round/);
  });
});
