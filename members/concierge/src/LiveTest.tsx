// The hidden connection test, at #live-test: is the socket to the PC open, how long does a message take, does it stay up silent, does audio come back.
import { useState, type JSX } from "react";
import { join } from "./recorder.ts";
import { captureTone, ECHO, errorText, median, playPcm16, whyClosed, type Live } from "./live.ts";
import { useLive } from "./useLive.ts";
import type { Switchboard } from "./switchboard.ts";
import { useNow } from "./useNow.ts";

const PINGS = 20;
const TONE_CHUNKS = 5;
const SILENT_MS = 5 * 60 * 1000;

type Silent =
  | { kind: "idle" }
  | { kind: "running"; start: number }
  | { kind: "done"; text: string };

const clock = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};
const ms = (x: number) => `${x.toFixed(1)} ms`;

export function LiveTest({ sb }: { sb: Switchboard }): JSX.Element {
  const [pings, setPings] = useState("");
  const [tone, setTone] = useState("");
  const [silent, setSilent] = useState<Silent>({ kind: "idle" });
  const [running, setRunning] = useState(false);

  const { conn, live, retry } = useLive(sb);

  async function measure(l: Live) {
    const times: number[] = [];
    try {
      for (let i = 0; i < PINGS; i++) times.push(await l.ping());
      setPings(
        `Round trip over ${PINGS} pings: median ${ms(median(times))}, worst ${ms(Math.max(...times))}.`,
      );
    } catch (e) {
      setPings(`Stopped after ${times.length} pings: ${errorText(e)}`);
    }
  }

  async function playTone(l: Live) {
    const sent: ArrayBuffer[] = [];
    const back: ArrayBuffer[] = [];
    const start = performance.now();
    const ctx = await captureTone(TONE_CHUNKS, (c) => {
      sent.push(c);
      l.send(ECHO, c);
    });
    try {
      await new Promise<void>((done, fail) => {
        const timer = setTimeout(
          () => fail(new Error("The tone didn't come back in 10 seconds.")),
          10_000,
        );
        l.onBinary((_, c) => {
          back.push(c.slice().buffer);
          if (back.length === TONE_CHUNKS) {
            clearTimeout(timer);
            done();
          }
        });
      });
      const same = back.every((c, i) =>
        new Uint8Array(c).every((b, j) => b === new Uint8Array(sent[i] ?? new ArrayBuffer(0))[j]),
      );
      const bytes = back.reduce((n, c) => n + c.byteLength, 0);
      setTone(
        `Tone came back ${same ? "identical" : "DIFFERENT"}: ${back.length} chunks, ${bytes} bytes, ${Math.round(performance.now() - start)} ms. Playing it.`,
      );
      await playPcm16(ctx, join(back));
      setTone((t) => t.replace("Playing it.", "Played."));
    } catch (e) {
      setTone(errorText(e));
    }
    l.onBinary(null);
    await ctx.close();
  }

  async function stayQuiet(l: Live) {
    const start = Date.now();
    setSilent({ kind: "running", start });
    const elapsed = new Promise<null>((done) => {
      setTimeout(() => done(null), SILENT_MS); // started before anything is awaited, so the 5 minutes are counted from the click
    });
    // The screen stays on, or this would test the phone's sleep and not the network.
    const lock =
      "wakeLock" in navigator ? await navigator.wakeLock.request("screen").catch(() => null) : null;
    const outcome = await Promise.race([elapsed, l.closed]);
    const took = Date.now() - start;
    if (outcome) {
      setSilent({ kind: "done", text: `Dropped after ${clock(took)}: ${whyClosed(outcome)}.` });
    } else {
      try {
        setSilent({
          kind: "done",
          text: `Silent for ${clock(took)} and still answering: a ping took ${ms(await l.ping())}.`,
        });
      } catch (e) {
        setSilent({
          kind: "done",
          text: `Silent for ${clock(took)}, then it didn't answer: ${errorText(e)}`,
        });
      }
    }
    await lock?.release();
  }

  const run = (job: (l: Live) => Promise<void>) => async () => {
    const l = live.current;
    if (!l) return;
    setRunning(true);
    await job(l);
    setRunning(false);
  };
  const open = conn.kind === "open";

  return (
    <main>
      <header>
        <h1>Live connection test</h1>
        <button
          type="button"
          className="link"
          onClick={() => {
            location.hash = "";
          }}
        >
          Back to Concierge
        </button>
      </header>

      <output className="phase">
        {conn.kind === "connecting" ? "Connecting…" : conn.kind === "open" ? conn.info : conn.why}
      </output>
      {conn.kind === "closed" && (
        <div className="controls">
          <button type="button" onClick={retry}>
            Try again
          </button>
        </div>
      )}

      <section aria-label="Round trip">
        <h2>Round trip</h2>
        <div className="controls">
          <button
            type="button"
            disabled={!open || running}
            onClick={() => void run((l) => measure(l))()}
          >
            Time {PINGS} pings
          </button>
        </div>
        <output>{pings}</output>
      </section>

      <section aria-label="Tone">
        <h2>Tone</h2>
        <div className="controls">
          <button
            type="button"
            disabled={!open || running}
            onClick={() => void run((l) => playTone(l))()}
          >
            Send a tone and play what comes back
          </button>
        </div>
        <output>{tone}</output>
      </section>

      <section aria-label="Silent socket">
        <h2>Silent socket</h2>
        <div className="controls">
          <button
            type="button"
            disabled={!open || running}
            onClick={() => void run((l) => stayQuiet(l))()}
          >
            Stay silent for 5 minutes
          </button>
        </div>
        {silent.kind === "running" && <Countdown start={silent.start} />}
        {silent.kind === "done" && <output>{silent.text}</output>}
      </section>
    </main>
  );
}

function Countdown({ start }: { start: number }) {
  const now = useNow(true);
  const left = start + SILENT_MS - now;
  return (
    <p>
      <progress
        aria-label="Time silent"
        max={SILENT_MS / 1000}
        value={Math.min(SILENT_MS, now - start) / 1000}
      />
      <br />
      {clock(left)} left, sending nothing. The screen is kept on.
    </p>
  );
}
