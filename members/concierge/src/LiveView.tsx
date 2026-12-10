// Live, full screen: talk, show things to the camera, and read what the PC says. End goes back to today's page.
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type JSX,
  type ReactNode,
  type RefObject,
} from "react";
import type { Entry, Request, Thumb, View } from "./liveState.ts";
import type { Switchboard } from "./switchboard.ts";
import { useLiveSession, type LiveSession } from "./useLiveSession.ts";
import { primeAudio } from "./liveMedia.ts";
import { none } from "./none.ts";
import "./live.css";

type Session = LiveSession;

// The menu's invoker: the browser opens and closes the popover itself. Spread, because React's types don't list these attributes yet.
const INVOKER = { commandfor: "live-menu", command: "toggle-popover" };
// A native switch where the browser has one (Safari); a plain checkbox, with the same label and state, elsewhere. Spread, because React's types don't list the attribute yet.
const SWITCH = { switch: "" };

type Viewing = { kind: "picture"; thumb: Thumb; of: string } | { kind: "camera" };

export function LiveView({ sb, onEnd }: { sb: Switchboard; onEnd: () => void }): JSX.Element {
  const s = useLiveSession(sb);
  const { setVideo } = s; // a state setter, used as a ref callback
  const [typing, setTyping] = useState(false);
  const [viewing, setViewing] = useState<Viewing | null>(null);
  const startOver = useRef<HTMLDialogElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const chat = useRef<HTMLDivElement>(null);
  const cam = useRef<HTMLDivElement>(null);
  const showCamera = s.camera.kind === "on" || s.camera.kind === "starting";
  useBeside(chat, cam, showCamera, s.view);

  if (s.mic.kind === "failed") {
    return (
      <div className="live" role="alert">
        <h1>Live needs the microphone</h1>
        <p>{s.mic.why}</p>
        <div className="live-bar">
          <button type="button" onClick={s.askAgain}>
            Try again
          </button>
          <button type="button" onClick={onEnd}>
            End
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="live">
      <div className="live-room">
        <section className="live-chat" aria-label="Conversation" ref={chat}>
          {s.view.entries.map((e) => (
            <EntryView
              key={e.kind === "card" ? e.id : `${e.kind}${e.n}`}
              e={e}
              s={s}
              onView={(thumb, of) => setViewing({ kind: "picture", thumb, of })}
            />
          ))}
          {(s.view.closer !== null || s.view.partial) && (
            <p className="live-partial">
              {s.view.closer === null
                ? s.view.partial
                : `Looking closer, at ${s.view.closer} pictures…`}
            </p>
          )}
        </section>
        {showCamera && (
          <div className="live-cam" ref={cam}>
            <video ref={setVideo} autoPlay playsInline muted aria-label="Camera" />
            <button
              type="button"
              className="live-camtap"
              aria-label="View the camera full screen"
              onClick={() => setViewing({ kind: "camera" })}
            />
            <CodeBanner s={s} />
          </div>
        )}
      </div>

      <footer>
        <Problems s={s} />
        {s.busy && <output className="live-busy">PC busy: voice only</output>}
        {typing && <TypeForm onSend={s.typed} />}
        <div className="live-bar">
          <Icon
            label={s.mic.kind === "off" ? "Microphone is off" : "Microphone is on"}
            on={s.mic.kind !== "off"}
            onClick={s.toggleMic}
          >
            <rect x="9" y="3" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
          </Icon>
          <Icon
            label={
              s.busy ? "Camera is off: the PC is busy" : s.camOn ? "Camera is on" : "Camera is off"
            }
            on={s.camOn}
            onClick={s.toggleCamera}
            disabled={s.busy}
          >
            <path d="M3 7h11a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H3zM15 11l6-3v8l-6-3" />
          </Icon>
          <button
            type="button"
            className="live-icon"
            aria-label="Type"
            aria-expanded={typing}
            onClick={() => setTyping((t) => !t)}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <rect x="3" y="6" width="18" height="12" rx="2" />
              <path d="M7 10h.01M11 10h.01M15 10h.01M8 14h8" />
            </svg>
          </button>
          <button
            type="button"
            className="live-icon"
            aria-label="More"
            aria-haspopup="menu"
            {...INVOKER}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="5" cy="12" r="1.4" />
              <circle cx="12" cy="12" r="1.4" />
              <circle cx="19" cy="12" r="1.4" />
            </svg>
          </button>
          <button type="button" className="live-icon" aria-label="End" onClick={onEnd}>
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
      </footer>

      <div id="live-menu" className="live-menu" popover="auto" ref={menu}>
        <button
          type="button"
          onClick={() => {
            menu.current?.hidePopover();
            startOver.current?.showModal();
          }}
        >
          Start over
        </button>
        <label className="live-switch">
          Keep pictures
          <input
            type="checkbox"
            role="switch"
            aria-checked={s.keepPictures}
            {...SWITCH}
            checked={s.keepPictures}
            onChange={(e) => s.setKeepPictures(e.target.checked)}
          />
        </label>
        <small>
          Pictures that go with a request are private files, deleted when the Operator is done. With
          this on they are kept like any upload.
        </small>
      </div>

      <dialog
        className="viewer"
        aria-label="Picture"
        ref={(d) => {
          if (d && viewing && !d.open) d.showModal();
        }}
        onClose={() => setViewing(null)}
        closedby="any"
      >
        {viewing?.kind === "picture" && <Picture thumb={viewing.thumb} of={viewing.of} s={s} />}
        {viewing?.kind === "camera" && <BigCamera stream={s.stream} />}
      </dialog>

      <dialog className="sheet" ref={startOver} aria-labelledby="start-over-title">
        <h1 id="start-over-title">Start over?</h1>
        <p>
          The screen and the PC&apos;s memory of this conversation are cleared. What was said stays
          in the file on the PC; nothing is deleted.
        </p>
        <form method="dialog">
          {/* oxlint-disable-next-line jsx-a11y/no-autofocus -- a confirmation starts on its safe choice (the dialog guide) */}
          <button type="submit" value="keep" autoFocus>
            Keep talking
          </button>
          <button
            type="submit"
            value="over"
            onClick={() => {
              s.startOver();
            }}
          >
            Start over
          </button>
        </form>
      </dialog>
    </div>
  );
}

/** Only what is wrong: there is no status line to read when all is well. */
function Problems({ s }: { s: Session }) {
  const { conn, view } = s;
  const lines: string[] = [];
  if (conn.kind === "connecting") lines.push(view.ready === null ? "Connecting…" : "Reconnecting…");
  else if (conn.kind === "closed") lines.push(conn.why);
  else if (view.ready && !view.ready.ear) lines.push("The PC's ear isn't ready yet.");
  if (s.camera.kind === "failed") lines.push(`${s.camera.why} Voice only.`);
  if (view.problem) lines.push(view.problem);
  return (
    <>
      {lines.map((text) => (
        <p key={text} className="live-problem" role="alert">
          {text}
          {conn.kind === "closed" && text === conn.why && (
            <button type="button" onClick={s.retry}>
              Try again
            </button>
          )}
        </p>
      ))}
    </>
  );
}

/** A bar icon: plain when on, amber with a slash when off. */
function Icon({
  label,
  on,
  onClick,
  disabled = false,
  children,
}: {
  label: string;
  on: boolean;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="live-icon"
      aria-pressed={on}
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        {children}
        <path className="off" d="M4 4l16 16" />
      </svg>
    </button>
  );
}

function TypeForm({ onSend }: { onSend: (text: string) => boolean }) {
  const [text, setText] = useState("");
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.focus(), []);
  return (
    <form
      className="live-type"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim() && onSend(text.trim())) setText("");
      }}
    >
      <input
        ref={field}
        aria-label="Type instead"
        placeholder="Type instead"
        autoComplete="off"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <button type="submit">Send</button>
    </form>
  );
}

function CodeBanner({ s }: { s: Session }) {
  const code = s.view.code;
  const dismiss = s.dismissCode;
  useEffect(() => {
    if (!code) return none;
    const t = setTimeout(dismiss, 2500);
    return () => clearTimeout(t);
  }, [code, dismiss]);
  return (
    <output className="live-code" data-on={code ? "" : undefined}>
      {code?.text}
    </output>
  );
}

function Pictures({
  list,
  of,
  onView,
}: {
  list: Thumb[];
  of: string;
  onView: (t: Thumb, of: string) => void;
}) {
  return (
    <div className="live-pics">
      {list.map((t, k) => (
        <button
          key={t.id}
          type="button"
          aria-label={`View picture ${k + 1} of ${list.length}, from "${of}"`}
          onClick={() => onView(t, of)}
        >
          <img src={t.small} alt="" />
        </button>
      ))}
    </div>
  );
}

function EntryView({
  e,
  s,
  onView,
}: {
  e: Entry;
  s: Session;
  onView: (t: Thumb, of: string) => void;
}) {
  if (e.kind === "answer")
    return (
      <div className="live-it">
        <p>{e.text}</p>
      </div>
    );
  if (e.kind === "said")
    return (
      <div className="live-me" data-route={e.route}>
        <p>{e.text}</p>
        {e.route === "none" && <small>not for me</small>}
        {e.thumbs.length > 0 && (
          <>
            <Pictures list={e.thumbs} of={e.text} onView={onView} />
            <small>{e.seen ? `Looks like: ${e.seen}` : "Nothing in particular in view"}</small>
          </>
        )}
        {e.closer && (
          <>
            <Pictures list={e.closer.thumbs} of={e.text} onView={onView} />
            <small>Looked closer, at {e.closer.count} pictures</small>
          </>
        )}
      </div>
    );
  const r = s.view.items.find((x) => x.id === e.id);
  return r ? <Card r={r} s={s} onView={onView} /> : null;
}

/** What a card says about where its request is. Nothing here claims more than happened. */
function state(r: Request): string {
  const change = r.kind === "change";
  if (r.state === "waiting")
    return "Waiting for the Operator's answer to the last one, then it goes with the others.";
  if (r.state === "confirm") return "Hard to undo, so it waits for you. Nothing was sent.";
  if (r.state === "sent")
    return change ? "Sent to the Operator. It can't be taken back." : "Asked the Operator…";
  if (r.state === "done") return change ? "✓ Done" : "✓ Answered";
  if (r.state === "stale")
    return `${change ? "Said" : "Asked"} more than 10 minutes ago, so it wasn't sent.`;
  if (r.state === "failed" || r.state === "lost" || r.unsure) return ""; // the card says what happened
  return "Sending…";
}

/** The button that sends a held request, with its words. */
function sendWords(r: Request): string | null {
  if (r.state === "confirm") return "Send";
  if (r.state === "failed") return "Try again";
  if (r.state === "stale" || (r.state === "" && r.unsure)) return "Send anyway";
  return null;
}

/** What the card says about pictures that went with the request. */
function pictures(r: Request): string | null {
  const p = r.sent_pictures;
  if (!p) return null;
  const n = p.count === 1 ? "1 picture" : `${p.count} pictures`;
  return p.private
    ? `${n} went with it, as private files: deleted once the Operator is done.`
    : `${n} went with it, kept.`;
}

function Card({
  r,
  s,
  onView,
}: {
  r: Request;
  s: Session;
  onView: (t: Thumb, of: string) => void;
}) {
  const facts = r.facts; // every exact value, even one already in the words: the user can check the code against what they hold
  const line = state(r);
  const send = sendWords(r); // a request that is held, hard to undo, too old, or not delivered is sent by a tap
  const sent = pictures(r);
  return (
    <article
      className="live-card"
      aria-label={`Request: ${r.want}`}
      data-state={r.state}
      data-unsure={r.unsure && !r.sent ? "" : undefined}
    >
      <p>{r.want}</p>
      {r.state === "sent" || r.state === "done" ? (
        <span />
      ) : (
        <button
          type="button"
          className="live-x"
          aria-label={`Remove: ${r.want}`}
          onClick={() => s.remove(r.id)}
        >
          ✕
        </button>
      )}
      {r.thumbs.length > 0 && <Pictures list={r.thumbs} of={r.want} onView={onView} />}
      {facts.length > 0 && <small>{facts.join(" · ")}</small>}
      {r.looks && <small>Looks like: {r.looks}</small>}
      {r.unsure && !r.sent && <small className="live-ask">{r.unsure}</small>}
      {(r.state === "failed" || r.state === "lost") && (
        <small className="live-ask">{r.answer}</small>
      )}
      {r.state === "done" && <p className="live-answer">{r.answer}</p>}
      {sent && <small>{sent}</small>}
      {r.plain && <small>Sent as you said it: the PC was busy.</small>}
      {send && (
        <button type="button" className="live-more" onClick={() => s.send(r.id)}>
          {send}
        </button>
      )}
      {line && (
        <small className="live-state" data-ok={r.state === "done" ? "" : undefined}>
          {line}
        </small>
      )}
    </article>
  );
}

/** The picture, full screen: the small one at once, the whole one when it arrives. */
function Picture({ thumb, of, s }: { thumb: Thumb; of: string; s: Session }) {
  const [whole, setWhole] = useState<string | null>(null);
  useEffect(() => {
    let url: string | null = null;
    let gone = false;
    void s.wholePicture(thumb.id).then((u) => {
      url = u;
      if (!gone && u) setWhole(u);
    });
    return () => {
      gone = true;
      if (url) URL.revokeObjectURL(url);
    };
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- asked once for each picture opened
  }, [thumb.id]);
  return (
    <>
      <Close />
      <img src={whole ?? thumb.small} alt={`What the camera saw while you said "${of}"`} />
    </>
  );
}

/** The live camera, full screen. */
function BigCamera({ stream }: { stream: MediaStream | null }) {
  return (
    <>
      <Close />
      <video
        autoPlay
        playsInline
        muted
        aria-label="Camera, full screen"
        ref={(v) => {
          // oxlint-disable-next-line react/immutability -- a DOM element's property, set once it is there
          if (v) v.srcObject = stream;
        }}
      />
    </>
  );
}

function Close() {
  return (
    <div className="bar">
      <form method="dialog">
        {/* oxlint-disable-next-line jsx-a11y/no-autofocus -- a modal starts on its way out */}
        <button type="submit" autoFocus>
          Close
        </button>
      </form>
    </div>
  );
}

/** Text keeps clear of the camera: whatever sits level with it is narrower. The camera floats over the scrolling conversation. */
function useBeside(
  chat: RefObject<HTMLDivElement | null>,
  cam: RefObject<HTMLDivElement | null>,
  on: boolean,
  view: View,
) {
  const flow = useRef(none);
  const watch = useRef<ResizeObserver | null>(null);
  // Follow the newest line only while the reader is at the bottom. Only the reader's own scrolling changes this; content growing never does.
  const stick = useRef(true);
  useEffect(() => {
    const box = chat.current;
    if (!box) return none;
    const beside = () => {
      const c = cam.current?.getBoundingClientRect();
      const shown = on && c && c.width > 0;
      box.style.setProperty("--cam-width", `${shown ? c.width : 0}px`);
      for (const el of box.children) {
        const was = el instanceof HTMLElement && "beside" in el.dataset;
        el.toggleAttribute(
          "data-beside",
          !!shown && el.getBoundingClientRect().top < c.bottom + (was ? 28 : 4),
        );
      }
    };
    flow.current = () => {
      beside();
      if (stick.current) box.scrollTo({ top: box.scrollHeight, behavior: "instant" }); // narrowing a line makes it taller
    };
    const onScroll = () => {
      // Any real move up, even a pixel or two of a slow drag, lets go; and a scroll never pulls back down, or a slow drag fights the page.
      stick.current = box.scrollHeight - box.scrollTop - box.clientHeight < 2;
      beside();
    };
    box.addEventListener("scroll", onScroll, { passive: true });
    const observer = new ResizeObserver(() => flow.current());
    watch.current = observer;
    observer.observe(box);
    if (cam.current) observer.observe(cam.current);
    return () => {
      box.removeEventListener("scroll", onScroll);
      observer.disconnect();
    };
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- the refs are stable; it is rebuilt when the camera comes or goes
  }, [on]);
  useLayoutEffect(() => {
    // A picture that loads or a line that wraps moves everything below it, so each line is watched too.
    for (const el of chat.current?.children ?? []) watch.current?.observe(el);
    flow.current();
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- runs after every change to the conversation, which is `view`
  }, [chat, view]);
}

/** The button on today's page that opens Live. */
export function GoLive(): JSX.Element {
  return (
    <button
      type="button"
      className="golive"
      onClick={() => {
        primeAudio(); // starts audio in this tap, which the browser may insist on
        location.hash = "#live";
      }}
    >
      Go live
    </button>
  );
}
