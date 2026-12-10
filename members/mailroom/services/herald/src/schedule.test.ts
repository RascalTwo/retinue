import { describe, expect, test } from "vitest";
import { lastBoundary, parseSchedule, parseSchedules, previousBoundary } from "./schedule.ts";

// Local wall clock throughout, so these build their expectations the same way — a bare `new Date`
// with no offset is local, which is exactly what a delivery time means to the person reading it.

function local(text: string): Date {
  return new Date(text);
}

describe("reading a delivery time", () => {
  test("Given a bare time, When it is read, Then it fires every day", () => {
    expect(parseSchedule("08:00")).toEqual({ hour: 8, minute: 0 });
  });

  test("Given a time with a day, When it is read, Then it fires on that day only", () => {
    expect(parseSchedule("Mon 08:00")).toEqual({ hour: 8, minute: 0, weekday: 1 });
  });

  test("Given a list, When it is read, Then every delivery time survives", () => {
    expect(parseSchedules("08:00, 17:00")).toEqual([
      { hour: 8, minute: 0 },
      { hour: 17, minute: 0 },
    ]);
  });

  // A mistyped delivery time that quietly did nothing would look exactly like a working one.
  test("Given nonsense, When it is read, Then it refuses rather than silently never firing", () => {
    expect(() => parseSchedule("half eight")).toThrow();
    expect(() => parseSchedule("25:00")).toThrow();
    expect(() => parseSchedule("Xyz 08:00")).toThrow();
  });
});

describe("finding the moment a schedule last fired", () => {
  test("Given the time has passed today, When the boundary is found, Then it is today's", () => {
    const at = previousBoundary({ hour: 8, minute: 0 }, local("2026-08-08T09:30:00"));

    expect(at).toEqual(local("2026-08-08T08:00:00"));
  });

  test("Given the time has not yet come today, When the boundary is found, Then it is yesterday's", () => {
    const at = previousBoundary({ hour: 8, minute: 0 }, local("2026-08-08T07:30:00"));

    expect(at).toEqual(local("2026-08-07T08:00:00"));
  });

  test("Given a weekly schedule mid-week, When the boundary is found, Then it is the most recent matching day", () => {
    // 2026-08-08 is a Saturday.
    const at = previousBoundary({ hour: 8, minute: 0, weekday: 1 }, local("2026-08-08T09:30:00"));

    expect(at).toEqual(local("2026-08-03T08:00:00"));
  });

  test("Given a weekly schedule before its time on its own day, When the boundary is found, Then it is a week earlier", () => {
    // 2026-08-03 is a Monday, and 07:30 is before the 08:00 delivery.
    const at = previousBoundary({ hour: 8, minute: 0, weekday: 1 }, local("2026-08-03T07:30:00"));

    expect(at).toEqual(local("2026-07-27T08:00:00"));
  });

  // The clocks changing must not move a delivery time. US DST ended 2026-11-01.
  test("Given the clocks went back overnight, When the boundary is found, Then the delivery time is still 08:00", () => {
    const at = previousBoundary({ hour: 8, minute: 0 }, local("2026-11-01T07:30:00"));

    expect(at).toEqual(local("2026-10-31T08:00:00"));
    expect(at.getHours()).toBe(8);
  });
});

describe("a bucket with several delivery times", () => {
  test("Given two times a day, When the latest boundary is found, Then it is whichever fired most recently", () => {
    const day = [
      { hour: 8, minute: 0 },
      { hour: 17, minute: 0 },
    ];

    expect(lastBoundary(day, local("2026-08-08T09:00:00"))).toEqual(local("2026-08-08T08:00:00"));
    expect(lastBoundary(day, local("2026-08-08T18:00:00"))).toEqual(local("2026-08-08T17:00:00"));
  });

  // `now` is the same drain with an empty timetable, which is what makes it drain on every poll.
  test("Given no delivery times at all, When the latest boundary is found, Then there is none", () => {
    expect(lastBoundary([], local("2026-08-08T09:00:00"))).toBeNull();
  });
});
