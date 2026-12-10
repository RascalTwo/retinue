/**
 * When each pile is delivered.
 *
 * `now` has no schedule at all — it drains on every poll, which is what "now" means. `day` and
 * `week` are latency tolerances rather than delivery times, so when they actually arrive is config
 * and nothing else in the system holds an opinion about it.
 */
export interface Schedule {
  /** Local wall-clock hour, 0–23. */
  hour: number;
  /** Local wall-clock minute, 0–59. */
  minute: number;
  /** Local day of the week, 0 = Sunday. Undefined means every day. */
  weekday?: number;
}

const WEEKDAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];

/**
 * Reads one schedule: `"08:00"` for every day, `"Mon 08:00"` for one day of the week.
 *
 * Local wall clock throughout. Verified 2026-08-08 that this needs nothing added to the `launchd`
 * plists: the running services carry no `TZ`, and `env -i node` still resolves (rechecked on Node 26, 2026-11-22) `America/Chicago`
 * from `/etc/localtime`.
 */
export function parseSchedule(text: string): Schedule {
  const match = /^(?:([a-z]{3})\s+)?(\d{1,2}):(\d{2})$/i.exec(text.trim());
  if (match === null) {
    throw new Error(`Bad schedule ${JSON.stringify(text)}; expected "08:00" or "Mon 08:00"`);
  }

  const [, day, hours, minutes] = match;
  const hour = Number(hours);
  const minute = Number(minutes);
  if (hour > 23 || minute > 59) throw new Error(`Bad schedule ${JSON.stringify(text)}`);

  if (day === undefined) return { hour, minute };

  const weekday = WEEKDAYS.indexOf(day.toLowerCase());
  if (weekday === -1) {
    throw new Error(`Bad day ${JSON.stringify(day)}; expected one of ${WEEKDAYS.join(", ")}`);
  }
  return { hour, minute, weekday };
}

/** Reads a comma-separated list — `"08:00, 17:00"` — into schedules. */
export function parseSchedules(text: string): Schedule[] {
  return text
    .split(",")
    .map((part) => part.trim())
    .filter((part) => part !== "")
    .map(parseSchedule);
}

/**
 * The most recent moment this schedule fired, at or before `now`.
 *
 * `setHours` and `setDate` work in local wall-clock terms, which is what makes this survive the
 * clocks changing: 08:00 stays 08:00 through both transitions, and stepping back a day steps back
 * to the same hour rather than to 24 hours of elapsed time. The one shape it cannot express is a
 * schedule inside the hour that does not exist on the spring-forward morning — `02:30` resolves to
 * `03:30` that day. Nothing is scheduled anywhere near it, and handling it would cost more than the
 * bug is worth.
 */
export function previousBoundary(schedule: Schedule, now: Date): Date {
  const at = new Date(now);
  at.setHours(schedule.hour, schedule.minute, 0, 0);
  if (at > now) at.setDate(at.getDate() - 1);
  if (schedule.weekday !== undefined) {
    at.setDate(at.getDate() - ((at.getDay() - schedule.weekday + 7) % 7));
  }
  return at;
}

/**
 * The latest moment any of a bucket's schedules fired, or null when it has none.
 *
 * A bucket is tracked as one thing rather than one row per schedule: a pile delivered at 17:00 is
 * the same pile that would have gone at 08:00, so what matters is only ever "when was this bucket
 * last emptied on purpose". Adding a third delivery time therefore needs no new bookkeeping.
 */
export function lastBoundary(schedules: Schedule[], now: Date): Date | null {
  let latest: Date | null = null;
  for (const schedule of schedules) {
    const boundary = previousBoundary(schedule, now);
    if (latest === null || boundary > latest) latest = boundary;
  }
  return latest;
}
