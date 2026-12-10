// The phone's way to talk to Claude, like the watch: tap to talk and review, hold (or Fast) to send after 5 s of quiet.
import { useEffect, useRef, useState, useSyncExternalStore, type JSX } from "react";
import { Attach, Thumbs } from "./attachments.tsx";
import { LiveTest } from "./LiveTest.tsx";
import { GoLive, LiveView } from "./LiveView.tsx";
import { join, record } from "./recorder.ts";
import {
  AUTOMATIC,
  connect,
  endpoint,
  type Answer,
  type Heard,
  type Row,
  type Status,
  type Switchboard,
  type Target,
} from "./switchboard.ts";
import { useAttachments } from "./useAttachments.ts";
import { useNow } from "./useNow.ts";

const SECRET_KEY = "concierge-secret";
const HOLD_MS = 500;

type Phase =
  | { kind: "idle" }
  | { kind: "listening"; fast: boolean; sendAt: number } // sendAt: when the quiet sends it, or 0 while talking
  | { kind: "transcribing"; doneAt: number }
  | { kind: "review"; text: string }
  | { kind: "uploading"; text: string } // sends by itself once the files are up
  | { kind: "sending"; text: string }
  | { kind: "waiting"; text: string; confirm: string }
  | { kind: "failed"; message: string };

const onHash = (change: () => void) => {
  addEventListener("hashchange", change);
  return () => removeEventListener("hashchange", change);
};

export function App(): JSX.Element {
  const [secret, setSecret] = useState(() => localStorage.getItem(SECRET_KEY));
  const hash = useSyncExternalStore(onHash, () => location.hash);
  if (!secret) return <SecretForm onSaved={setSecret} />;
  if (hash === "#live-test") return <LiveTest sb={connect(secret)} />; // no button leads here
  if (hash === "#live")
    return (
      <LiveView
        sb={connect(secret)}
        onEnd={() => {
          location.hash = "";
        }}
      />
    );
  return (
    <Talk
      sb={connect(secret)}
      secret={secret}
      onForget={() => {
        localStorage.removeItem(SECRET_KEY);
        setSecret(null);
      }}
    />
  );
}

function SecretForm({ onSaved }: { onSaved: (s: string) => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  return (
    <main>
      <h1>Concierge</h1>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const s = value.trim();
          void connect(s)
            .check()
            .then((ok) => {
              if (!ok) {
                setError("That secret was refused.");
                return;
              }
              localStorage.setItem(SECRET_KEY, s);
              onSaved(s);
            });
        }}
      >
        <label>
          Secret
          <input
            type="password"
            autoComplete="current-password"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            required
          />
        </label>
        <button type="submit">Save</button>
        <p role="alert">{error}</p>
      </form>
    </main>
  );
}

function Talk({ sb, secret, onForget }: { sb: Switchboard; secret: string; onForget: () => void }) {
  const files = useAttachments(secret);
  const [draft, setDraft] = useState("");
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [target, setTarget] = useState<Target>(AUTOMATIC);
  const [status, setStatus] = useState<Status | null>(null);
  const chunks = useRef<ArrayBuffer[]>([]);
  const stop = useRef<(() => Promise<void>) | null>(null);
  const waiting = useRef(false);
  const holdBack = useRef(false);

  function show(a: Answer) {
    setAnswer(a);
    setTarget({ label: a.from, replyTo: a.pane, said: a.text }); // talking next replies to it, as on the watch
  }

  useEffect(() => {
    void sb.latest(false).then((a) => a && show(a));
    const check = () => void sb.status().then(setStatus);
    check();
    const every = setInterval(check, 30_000);
    return () => clearInterval(every);
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- once per page load, like the watch app's launch
  }, []);

  async function deliver(text: string, typed: boolean) {
    waiting.current = false;
    holdBack.current = false;
    if (files.items.length > 0) setPhase({ kind: "uploading", text });
    const media = await files.ready();
    if (!typed && text) setDraft((d) => d || text); // kept here until it's sent, so a failure never loses what you said
    if (holdBack.current) return;
    if (!media || !(text || media.length > 0)) {
      setPhase(
        media
          ? { kind: "idle" }
          : { kind: "failed", message: "A file didn't upload. Remove it, then send." },
      );
      return;
    }
    setPhase({ kind: "sending", text });
    const [ok, reply] = await sb.deliver(text, target, typed, media);
    if (!ok) {
      setPhase({ kind: "failed", message: reply });
      return;
    }
    files.clear();
    setDraft((d) => (d === text || d.trim() === text ? "" : d));
    setPhase({ kind: "waiting", text, confirm: reply });
    waiting.current = true;
    while (waiting.current) {
      const a = await sb.latest(true); // asking holds the phone notification back while this page shows it
      if (a) {
        waiting.current = false;
        show(a);
        navigator.vibrate?.([200, 100, 60]);
        setPhase({ kind: "idle" });
        return;
      }
      await new Promise((r) => {
        setTimeout(r, 3000);
      });
    }
  }

  async function finish(fast: boolean) {
    const s = stop.current;
    stop.current = null;
    if (!s) return;
    await s();
    const audio = join(chunks.current);
    if (!audio.byteLength) {
      setPhase({ kind: "idle" });
      return;
    }
    setPhase({ kind: "transcribing", doneAt: Date.now() + sb.estimate(audio.byteLength) });
    const [ok, text] = await sb.transcribe(audio);
    if (!ok || !text) setPhase({ kind: "failed", message: ok ? "Heard nothing." : text });
    else if (fast) await deliver(text, false);
    else setPhase({ kind: "review", text });
  }

  async function start(fast: boolean) {
    waiting.current = false; // talking again stops waiting; a late answer still arrives as a notification
    chunks.current = [];
    let feed: ((c: ArrayBuffer) => void) | null = null;
    if (fast) {
      feed = endpoint(
        () => void finish(true),
        (left) => setPhase({ kind: "listening", fast: true, sendAt: left && Date.now() + left }),
      );
    }
    try {
      stop.current = await record((c) => {
        chunks.current.push(c);
        feed?.(c);
      });
      navigator.vibrate?.(fast ? [60, 80, 60] : 60);
      setPhase({ kind: "listening", fast, sendAt: 0 });
    } catch (e) {
      setPhase({
        kind: "failed",
        message: `No microphone: ${e instanceof Error ? e.message : String(e)}`,
      });
    }
  }

  async function cancel() {
    const s = stop.current;
    stop.current = null;
    await s?.();
    setPhase({ kind: "idle" });
  }

  async function pick(row: Row) {
    setTarget({ label: row.name, replyTo: row.pane });
    const c = await sb.chat(row.pane);
    setAnswer(
      c ?? { from: row.name, text: "Couldn't load it. Talking still sends to it.", pane: row.pane },
    );
  }

  const listening = phase.kind === "listening";
  const busy =
    phase.kind === "transcribing" || phase.kind === "uploading" || phase.kind === "sending";

  return (
    <main>
      <Machines status={status} />

      <section aria-label="Talk">
        <GoLive />
        <To target={target} onTarget={setTarget} />
        <Thumbs a={files} locked={phase.kind === "sending"} />
        <div className="controls">
          <TalkButton
            busy={busy}
            fast={listening ? phase.fast : null}
            onStart={(fast) => void start(fast)}
            onFinish={(fast) => void finish(fast)}
          />
          {listening ? (
            <button type="button" onClick={() => void cancel()}>
              Cancel
            </button>
          ) : (
            <button type="button" disabled={busy} onClick={() => void start(true)}>
              Fast
            </button>
          )}
        </div>

        <output aria-busy={busy} className="phase">
          <PhaseView key={countdown(phase)} phase={phase} />
        </output>
        {phase.kind === "review" && (
          <div className="controls">
            <button type="button" onClick={() => void deliver(phase.text, false)}>
              Send
            </button>
            <button type="button" onClick={() => setPhase({ kind: "idle" })}>
              Discard
            </button>
          </div>
        )}
        {phase.kind === "uploading" && (
          <div className="controls">
            <button
              type="button"
              onClick={() => {
                holdBack.current = true;
                setPhase({ kind: "idle" });
              }}
            >
              Wait, don&apos;t send
            </button>
          </div>
        )}
        {phase.kind !== "review" && (
          <Compose
            draft={draft}
            onDraft={setDraft}
            files={files.items.length}
            locked={busy || listening}
            onFiles={(picked) => files.add(picked)}
            onSend={() => void deliver(draft.trim(), true)}
          />
        )}
      </section>

      {answer && (
        <section aria-label="Answer" className="answer">
          <h2>{answer.from}</h2>
          <p>{answer.text}</p>
        </section>
      )}

      <Lists sb={sb} onPick={(r) => void pick(r)} />

      <footer>
        <button type="button" className="link" onClick={onForget}>
          Forget secret
        </button>
      </footer>
    </main>
  );
}

function Machines({ status }: { status: Status | null }) {
  return (
    <header>
      <h1>Concierge</h1>
      <output className="machines">
        {status === null
          ? "Checking…"
          : status.pc === "down"
            ? "PC offline: nothing can be sent"
            : status.mac === "asleep"
              ? "Mac asleep: its sessions can't be reached"
              : "PC and Mac up"}
      </output>
    </header>
  );
}

function To({ target, onTarget }: { target: Target; onTarget: (t: Target) => void }) {
  const choices: Target[] = [
    AUTOMATIC,
    { label: "Operator", to: "operator" },
    { label: "New chat", to: "new" },
  ];
  return (
    <p>
      To: <strong>{target.label}</strong>{" "}
      {choices
        .filter((c) => c.label !== target.label)
        .map((c) => (
          <button key={c.label} type="button" className="link" onClick={() => onTarget(c)}>
            {c.label}
          </button>
        ))}
    </p>
  );
}

/** Tap to talk, hold for fast mode. fast: null when not listening. */
function TalkButton({
  busy,
  fast,
  onStart,
  onFinish,
}: {
  busy: boolean;
  fast: boolean | null;
  onStart: (fast: boolean) => void;
  onFinish: (fast: boolean) => void;
}) {
  const hold = useRef<{ timer: number; fired: boolean }>({ timer: 0, fired: false });
  const stopTimer = () => clearTimeout(hold.current.timer);
  return (
    <button
      type="button"
      className="talk"
      disabled={busy}
      aria-pressed={fast !== null}
      onPointerDown={() => {
        if (fast !== null || busy) return;
        hold.current.fired = false;
        hold.current.timer = window.setTimeout(() => {
          hold.current.fired = true;
          onStart(true);
        }, HOLD_MS);
      }}
      onPointerUp={stopTimer}
      onPointerLeave={stopTimer}
      onPointerCancel={stopTimer}
      onContextMenu={(e) => e.preventDefault()}
      onClick={() => {
        if (hold.current.fired) hold.current.fired = false; // the hold already started fast mode
        else if (fast === null) onStart(false);
        else onFinish(fast);
      }}
    >
      {fast === null ? "Talk" : fast ? "Send now" : "Stop"}
    </button>
  );
}

/** Typing instead of talking, and attaching. */
function Compose({
  draft,
  onDraft,
  files,
  locked,
  onFiles,
  onSend,
}: {
  draft: string;
  onDraft: (text: string) => void;
  files: number;
  locked: boolean;
  onFiles: (files: File[]) => void;
  onSend: () => void;
}) {
  return (
    <form
      className="compose"
      onSubmit={(e) => {
        e.preventDefault();
        onSend();
      }}
    >
      <label>
        <span className="hidden">Message</span>
        <textarea
          rows={1}
          placeholder="Type instead of talking"
          value={draft}
          readOnly={locked}
          onChange={(e) => onDraft(e.currentTarget.value)}
        />
      </label>
      <div className="controls">
        <Attach onFiles={onFiles} disabled={locked} />
        <button type="submit" disabled={locked || !(draft.trim() || files)}>
          {files ? `Send with ${files} file${files > 1 ? "s" : ""}` : "Send"}
        </button>
      </div>
    </form>
  );
}

/** Both machines' sessions (a sleeping Mac's greyed out), and every transcription marked sent or not. */
function Lists({ sb, onPick }: { sb: Switchboard; onPick: (r: Row) => void }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [heard, setHeard] = useState<Heard[]>([]);
  return (
    <>
      <details
        onToggle={(e) => {
          if (e.currentTarget.open) void sb.sessions().then(setRows);
        }}
      >
        <summary>Sessions</summary>
        <ul className="rows">
          {rows.map((r) => (
            <li key={r.pane}>
              <button type="button" disabled={r.asleep} onClick={() => onPick(r)}>
                <span className="name">{r.name}</span>{" "}
                <span className="info">
                  {r.machine} · {r.info}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </details>

      <details
        onToggle={(e) => {
          if (e.currentTarget.open) void sb.history().then(setHeard);
        }}
      >
        <summary>History</summary>
        <ul className="rows">
          {heard.map((h, i) => (
            <li key={`${h.at}-${i}`} className={h.sent ? "" : "unsent"}>
              <time>{h.at.slice(5, 16).replace("T", " ")}</time> {h.text}{" "}
              <em>
                {h.sent ? `sent${h.to ? ` to ${h.to}` : ""}` : "not sent"}
                {h.private && `, ${privateFiles(h.private, h.deleted)}`}
              </em>
            </li>
          ))}
        </ul>
      </details>
    </>
  );
}

function privateFiles(n: number, deleted?: string): string {
  const files = n > 1 ? `${n} private files` : "private file";
  if (!deleted) return `${files} not deleted yet`;
  return `${files} deleted ${deleted.slice(5, 16).replace("T", " ")}`;
}

/** One key per countdown, so a new one doesn't start from the last one's now. */
const countdown = (p: Phase) => `${p.kind}-${p.kind === "listening" ? p.sendAt : ""}`;

const secondsUntil = (at: number, now: number) => Math.ceil((at - now) / 1000);

function PhaseView({ phase }: { phase: Phase }) {
  const now = useNow(
    phase.kind === "transcribing" || (phase.kind === "listening" && phase.sendAt > 0),
  );
  switch (phase.kind) {
    case "listening":
      return (
        <p>
          {phase.fast
            ? phase.sendAt
              ? `Quiet. Sending in ${Math.max(1, secondsUntil(phase.sendAt, now))} s…`
              : "Listening (fast)…"
            : "Listening… tap Stop when done."}
        </p>
      );
    case "transcribing":
      return (
        <p>
          {secondsUntil(phase.doneAt, now) > 0
            ? `Transcribing, about ${secondsUntil(phase.doneAt, now)} s…`
            : "Transcribing, almost there…"}
        </p>
      );
    case "review":
      return <p className="heard">{phase.text}</p>;
    case "uploading":
      return <p>Sending once the files are up… {phase.text}</p>;
    case "sending":
      return <p>Sending: {phase.text || "your files"}</p>;
    case "waiting":
      return (
        <p>
          {phase.confirm}. Waiting for the answer… <span className="heard">{phase.text}</span>
        </p>
      );
    case "failed":
      return <p className="failed">{phase.message}</p>;
    case "idle":
      return null;
  }
  return null; // unreachable while the switch is exhaustive; consistent-return can't see that
}
