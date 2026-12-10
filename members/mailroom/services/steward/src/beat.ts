import { Cron } from "croner";

/**
 * When a mailbox may next take a turn.
 *
 * This replaced a minimum interval in milliseconds, and the difference is wall-clock anchoring: an
 * interval says "twenty-four hours after the last poll", which lands at whatever time the service
 * happened to be restarted, while a cron says "seven in the morning" and keeps saying it. For the
 * mailboxes read once or twice a day that is the whole point — the owner wants them read at a time
 * they will look, not at a time `launchd` last brought the process back.
 */
export interface Beat {
  /**
   * True when a mailbox last polled at `since` is due again by `now`.
   *
   * A mailbox that has never been polled is not asked — {@link mailboxesDue} gives it a turn
   * outright — so there is no "never" case here to get wrong.
   */
  due(since: Date, now: Date): boolean;
}

/** Every cycle, which is what a mailbox reached by a plain API call can afford. */
export const everyCycle: Beat = { due: () => true };

/**
 * The beat a cron expression describes, in this machine's local time.
 *
 * Local rather than UTC because the expressions are the owner's working hours — `0 7 * * *` means
 * seven in the morning where the laptop is, and a schedule that drifts an hour under daylight
 * saving is a schedule nobody would have written.
 *
 * Undefined is "no schedule configured", which is {@link everyCycle}. That is the default for Gmail
 * and the reason adding a rate to one mailbox says nothing about the others.
 */
export function beatFor(expression: string | undefined, label: string): Beat {
  if (expression === undefined) return everyCycle;

  let schedule: Cron;
  try {
    schedule = new Cron(expression);
  } catch (cause) {
    throw new Error(`${label} has an unreadable schedule: ${expression}`, { cause });
  }
  // A well-formed expression can still name a moment that never arrives — `0 0 30 2 *` is February
  // the 30th — and croner reports that by having no next run rather than by throwing. Left alone it
  // is the exact failure this service exists to prevent: a mailbox nothing ever reads, in a process
  // whose log says it is healthy. Refuse it at boot, where a human is watching.
  if (schedule.nextRun() === null) {
    throw new Error(`${label} has a schedule that never comes round: ${expression}`);
  }

  return {
    due: (since, now) => {
      // Asked from the last poll rather than from now, so a beat missed while the laptop was shut
      // fires once on the next cycle instead of being skipped to the following one.
      const next = schedule.nextRun(since);
      return next !== null && next <= now;
    },
  };
}
