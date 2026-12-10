import { afterEach, describe, expect, test } from "vitest";
import { loadConfig } from "./config.ts";

// `herald` refuses to start without these two, so every case below needs them present.
const CREDENTIALS = { DISCORD_BOT_TOKEN: "token", DISCORD_OWNER_ID: "999" };

/**
 * Every variable these tests speak for.
 *
 * Cleared before each case and restored after, because the services run with the real `.env` loaded —
 * so "given nothing is configured" would otherwise mean "given whatever this machine happens to
 * have", and adding a line to `.env` would break a test for no reason.
 */
const CONTROLLED = [
  "DISCORD_BOT_TOKEN",
  "DISCORD_OWNER_ID",
  "DISCORD_API",
  "PHOENIX_OTLP_ENDPOINT",
  "DIGEST_DAY_AT",
  "DIGEST_WEEK_AT",
  "DIGEST_DAY_WHEN_EMPTY",
  "DIGEST_WEEK_WHEN_EMPTY",
  "NTFY_URL",
  "NTFY_TOPIC",
  "NTFY_TOKEN",
  "NTFY_ACK_TOKEN",
];

const original = new Map(CONTROLLED.map((name) => [name, process.env[name]]));

/** `Reflect.deleteProperty` rather than `delete`, which the lint rules forbid on a computed key. */
function unset(name: string): void {
  Reflect.deleteProperty(process.env, name);
}

function env(values: Record<string, string>): void {
  for (const name of CONTROLLED) unset(name);
  for (const [name, value] of Object.entries({ ...CREDENTIALS, ...values })) {
    process.env[name] = value;
  }
}

afterEach(() => {
  for (const [name, value] of original) {
    if (value === undefined) unset(name);
    else process.env[name] = value;
  }
});

describe("turning tracing off", () => {
  // `.env.example` says to empty this to turn tracing off, and emptying it used to kill the service
  // at boot: an empty string is not undefined, so it reached the OTLP exporter and failed to parse
  // as a URL. Nothing caught it because nothing ever set the variable to blank rather than removing
  // the line.
  test("Given an empty tracing endpoint, When config is read, Then it counts as off rather than as a blank url", () => {
    env({ PHOENIX_OTLP_ENDPOINT: "" });

    expect(loadConfig().otlpEndpoint).toBeUndefined();
  });

  test("Given a real tracing endpoint, When config is read, Then it survives", () => {
    env({ PHOENIX_OTLP_ENDPOINT: "http://localhost:6784/v1/traces" });

    expect(loadConfig().otlpEndpoint).toBe("http://localhost:6784/v1/traces");
  });
});

describe("when each pile is delivered", () => {
  test("Given no schedules configured, When config is read, Then day and week have sensible ones and now has none", () => {
    env({});
    const plans = loadConfig().plans;

    // `now` drains on every poll, which is the whole reason it carries no timetable.
    expect(plans.now.schedules).toEqual([]);
    expect(plans.day.schedules).toEqual([
      { hour: 8, minute: 0 },
      { hour: 17, minute: 0 },
    ]);
    expect(plans.week.schedules).toEqual([
      { hour: 8, minute: 0, weekday: 1 },
      { hour: 17, minute: 0, weekday: 5 },
    ]);
  });

  test("Given schedules in the environment, When config is read, Then they replace the defaults", () => {
    env({ DIGEST_DAY_AT: "06:30", DIGEST_WEEK_AT: "Sun 20:00" });
    const plans = loadConfig().plans;

    expect(plans.day.schedules).toEqual([{ hour: 6, minute: 30 }]);
    expect(plans.week.schedules).toEqual([{ hour: 20, minute: 0, weekday: 0 }]);
  });

  test("Given an empty pile, When nothing says otherwise, Then the boundary stays quiet", () => {
    env({});

    expect(loadConfig().plans.day.whenEmpty).toBe("quiet");
  });

  test("Given a bucket told to speak up, When config is read, Then it will say there is nothing", () => {
    env({ DIGEST_DAY_WHEN_EMPTY: "say" });

    expect(loadConfig().plans.day.whenEmpty).toBe("say");
  });

  // A mistyped delivery time that quietly never fired would look exactly like a working one.
  test("Given a schedule that cannot be read, When config is read, Then it refuses to start", () => {
    env({ DIGEST_DAY_AT: "half eight" });

    expect(() => loadConfig()).toThrow();
  });

  test("Given nonsense for the empty-pile setting, When config is read, Then it refuses to start", () => {
    env({ DIGEST_DAY_WHEN_EMPTY: "maybe" });

    expect(() => loadConfig()).toThrow();
  });
});

describe("copying announcements to ntfy", () => {
  test("Given no ntfy url, When config is read, Then herald speaks to Discord alone", () => {
    env({});

    expect(loadConfig().ntfy).toBeUndefined();
  });

  test("Given an ntfy url but no tokens, When config is read, Then it refuses rather than 403 on every send", () => {
    env({ NTFY_URL: "https://ntfy.example" });

    expect(() => loadConfig()).toThrow(/NTFY_TOKEN/);
  });

  test("Given an ntfy url with a trailing slash and both tokens, When config is read, Then the topic defaults to herald", () => {
    env({ NTFY_URL: "https://ntfy.example/", NTFY_TOKEN: "tk_pub", NTFY_ACK_TOKEN: "tk_ack" });

    expect(loadConfig().ntfy).toEqual({
      url: "https://ntfy.example",
      topic: "herald",
      token: "tk_pub",
      ackToken: "tk_ack",
    });
  });
});
