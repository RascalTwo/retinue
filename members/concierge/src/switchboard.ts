// The watch app's own switchboard client and quiet detector, typed for the page. One copy of each, shared (Q5).
import makeClient from "../../switchboard/watch-app/src/pkjs/client.js";
import makeEndpoint from "../../switchboard/watch-app/src/pkjs/endpoint.js";
import type { Media } from "./useAttachments.ts";

export type Answer = { from: string; text: string; pane: string };
export type Row = {
  pane: string;
  name: string;
  info: string;
  machine: string;
  asleep: boolean;
  status: string;
};
export type Heard = {
  at: string;
  text: string;
  sent: boolean;
  to?: string;
  private?: number; // how many private files went with it
  deleted?: string; // when they were
};
export type Status = { pc: "up" | "down"; mac: "awake" | "asleep" | "unknown" };

type Raw = {
  post(
    path: string,
    body: string,
    type: string,
    done: (status: number, text: string) => void,
    timeout?: number,
  ): void;
  latest(waiting: boolean, done: (a: Partial<Answer>) => void): void;
  sessions(done: (rows: Row[]) => void): void;
  chat(pane: string, done: (c: Answer | null) => void): void;
  transcribe(audio: ArrayBuffer, done: (ok: boolean, text: string) => void): void;
  deliver(
    text: string,
    to: string,
    replyTo: string,
    said: string,
    done: (ok: boolean, reply: string) => void,
    extra: { typed?: true; media?: Media[] },
  ): void;
  history(done: (h: Heard[]) => void): void;
  status(done: (s: Status | null) => void): void;
  estimate(bytes: number): number;
};

export type Ticket =
  | { kind: "ok"; t: string }
  | { kind: "refused" } // the secret was wrong
  | { kind: "offline" } // the door answered, but the PC didn't
  | { kind: "failed"; why: string };

/** What the door's answer to POST /live/ticket means. A 200 that isn't JSON is the door saying "PC offline". */
export function ticketFrom(status: number, text: string): Ticket {
  if (status === 401) return { kind: "refused" };
  if (status === 0) return { kind: "failed", why: text };
  if (status !== 200) return { kind: "failed", why: `The ticket request failed (${status}).` };
  let reply: unknown = null;
  try {
    reply = JSON.parse(text);
  } catch {
    return { kind: "offline" };
  }
  if (typeof reply === "object" && reply !== null && "t" in reply && typeof reply.t === "string")
    return { kind: "ok", t: reply.t };
  return { kind: "failed", why: "The ticket reply had no ticket in it." };
}

export type Target = { label: string; to?: "operator" | "new"; replyTo?: string; said?: string };
export const AUTOMATIC: Target = { label: "Automatic" };

export type Switchboard = {
  check(): Promise<boolean>;
  latest(waiting: boolean): Promise<Answer | null>;
  sessions(): Promise<Row[]>;
  chat(pane: string): Promise<Answer | null>;
  transcribe(audio: ArrayBuffer): Promise<[boolean, string]>;
  deliver(text: string, t: Target, typed: boolean, media: Media[]): Promise<[boolean, string]>;
  history(): Promise<Heard[]>;
  status(): Promise<Status | null>;
  estimate(bytes: number): number;
  /** A one-use ticket for the live socket. */
  ticket(): Promise<Ticket>;
};

const whole = (a: Partial<Answer>): Answer | null =>
  a.text && a.from !== undefined && a.pane !== undefined
    ? { from: a.from, text: a.text, pane: a.pane }
    : null;

export function connect(secret: string, base = ""): Switchboard {
  const c = (makeClient as (base: string, secret: string) => Raw)(base, secret);
  return {
    /** True when the door lets this secret in. */
    check: () =>
      new Promise<boolean>((ok) =>
        c.post("/status", "", "application/json", (status) => ok(status === 200), 8000),
      ),
    latest: (waiting: boolean) =>
      new Promise<Answer | null>((ok) => c.latest(waiting, (a) => ok(whole(a)))),
    sessions: () => new Promise<Row[]>((ok) => c.sessions(ok)),
    chat: (pane: string) => new Promise<Answer | null>((ok) => c.chat(pane, ok)),
    transcribe: (audio: ArrayBuffer) =>
      new Promise<[boolean, string]>((ok) => c.transcribe(audio, (y, t) => ok([y, t]))),
    deliver: (text: string, t: Target, typed: boolean, media: Media[]) =>
      new Promise<[boolean, string]>((ok) =>
        c.deliver(text, t.to ?? "", t.replyTo ?? "", t.said ?? "", (y, r) => ok([y, r]), {
          ...(typed ? { typed: true } : {}),
          ...(media.length > 0 ? { media } : {}),
        }),
      ),
    history: () => new Promise<Heard[]>((ok) => c.history(ok)),
    status: () => new Promise<Status | null>((ok) => c.status(ok)),
    estimate: (bytes: number) => c.estimate(bytes),
    ticket: () =>
      new Promise<Ticket>((ok) =>
        c.post(
          "/live/ticket",
          "",
          "application/json",
          (status, text) => ok(ticketFrom(status, text)),
          8000,
        ),
      ),
  };
}

/** feed(chunk) for fast mode: done('quiet' | 'nothing') once, counting(ms left, or 0 when talking resumes). */
export const endpoint = makeEndpoint as (
  done: (reason: string) => void,
  counting: (left: number) => void,
) => (chunk: ArrayBuffer) => void;
