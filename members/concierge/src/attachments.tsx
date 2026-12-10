// What attaching looks like: the sheet, and a thumbnail for each file until its message is sent.
import { useEffect, useRef, useState, type JSX } from "react";
import type { Attachments, Item } from "./useAttachments.ts";

function stateText({ progress, file }: Item): string {
  switch (progress.state) {
    case "done":
      return "Ready";
    case "failed":
      return progress.error;
    case "queued":
      return "Queued";
    case "waiting":
      return "No signal…";
    case "uploading":
      return `${Math.floor((100 * progress.have) / Math.max(1, file.size))}%`;
  }
  return ""; // unreachable while the switch is exhaustive; consistent-return can't see that
}

export function Thumbs({ a, locked }: { a: Attachments; locked: boolean }): JSX.Element | null {
  const [viewing, setViewing] = useState("");
  const viewed = a.items.find((i) => i.upload.id === viewing);
  if (a.items.length === 0 && !a.problem) return null;
  return (
    <>
      <ul className="thumbs" aria-label="Attached">
        {a.items.map((i) => (
          <li key={i.upload.id} className={i.progress.state}>
            <button
              type="button"
              className="frame"
              aria-label={`View ${i.file.name}`}
              onClick={() => setViewing(i.upload.id)}
            >
              <Preview item={i} />
            </button>
            <button
              type="button"
              className="lock"
              aria-label={`Private: ${i.file.name}`}
              aria-pressed={i.private}
              disabled={locked}
              onClick={() => a.lock(i.upload.id)}
            >
              <Padlock closed={i.private} />
            </button>
            <button
              type="button"
              className="remove"
              aria-label={`Remove ${i.file.name}`}
              disabled={locked}
              onClick={() => a.remove(i.upload.id)}
            >
              <span aria-hidden="true">✕</span>
            </button>
            {i.progress.state !== "done" && i.progress.state !== "failed" && (
              <progress
                aria-label={`Uploading ${i.file.name}`}
                max={i.file.size}
                value={i.progress.have}
              />
            )}
            <span className="state">
              {i.private && "Private · "}
              {stateText(i)}
            </span>
          </li>
        ))}
      </ul>
      <p role="alert" className="failed">
        {a.problem}
      </p>
      {viewed && (
        <Viewer
          key={viewing}
          item={viewed}
          locked={locked}
          onLock={() => a.lock(viewing)}
          onClose={() => setViewing("")}
        />
      )}
    </>
  );
}

/** One file, filling the screen; a video plays with its sound. The back gesture closes it too. */
function Viewer({
  item: { file, preview, private: hidden },
  locked,
  onLock,
  onClose,
}: {
  item: Item;
  locked: boolean;
  onLock: () => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [broken, setBroken] = useState(false);
  useEffect(() => dialog.current?.showModal(), []);
  return (
    <dialog ref={dialog} className="viewer" aria-label={file.name} onClose={onClose}>
      {broken ? (
        <p>This browser can&apos;t show {file.name}. It still sends.</p>
      ) : file.type.startsWith("video/") ? (
        // oxlint-disable-next-line jsx-a11y/media-has-caption -- your own recording, just made: there are no captions to give
        <video
          src={preview}
          controls
          autoPlay
          playsInline
          aria-label={file.name}
          onError={() => setBroken(true)}
        />
      ) : (
        <img src={preview} alt={file.name} onError={() => setBroken(true)} />
      )}
      <div className="bar">
        <button type="button" aria-pressed={hidden} disabled={locked} onClick={onLock}>
          <Padlock closed={hidden} /> {hidden ? "Private: deleted after use" : "Make private"}
        </button>
        <button type="button" onClick={() => dialog.current?.close()}>
          Close
        </button>
      </div>
    </dialog>
  );
}

function Padlock({ closed }: { closed: boolean }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d={closed ? "M8 11V7a4 4 0 0 1 8 0v4" : "M8 11V7a4 4 0 0 1 7.7-1.5"} />
      <rect x="5" y="11" width="14" height="9" rx="2" />
    </svg>
  );
}

function Preview({ item: { file, preview } }: { item: Item }) {
  const [broken, setBroken] = useState(false);
  if (broken) return <span className="noview">{file.name}</span>;
  if (file.type.startsWith("video/"))
    return (
      <>
        <video
          src={`${preview}#t=0.1`}
          muted
          playsInline
          preload="metadata"
          aria-label={file.name}
          onError={() => setBroken(true)}
        />
        <span className="play" aria-hidden="true">
          ▶
        </span>
      </>
    );
  return <img src={preview} alt={file.name} onError={() => setBroken(true)} />;
}

/** The Attach button and its sheet. Camera choices are their own: one mixed picker may leave the camera out. */
export function Attach({
  onFiles,
  disabled,
}: {
  onFiles: (files: File[]) => void;
  disabled: boolean;
}): JSX.Element {
  const sheet = useRef<HTMLDialogElement>(null);
  useEffect(() => sheet.current?.setAttribute("closedby", "any"), []); // a tap outside closes it, where the browser can
  const choices = [
    { label: "Take a photo", accept: "image/*", capture: true },
    { label: "Record a video", accept: "video/*", capture: true },
    { label: "Choose from gallery", accept: "image/*,video/*", capture: false },
  ];
  return (
    <>
      <button type="button" disabled={disabled} onClick={() => sheet.current?.showModal()}>
        Attach
      </button>
      <dialog ref={sheet} className="sheet" aria-label="Attach">
        {choices.map((c) => (
          <label key={c.label} className="choice">
            {c.label}
            <input
              type="file"
              accept={c.accept}
              multiple={!c.capture}
              {...(c.capture ? { capture: "environment" as const } : {})}
              onChange={(e) => {
                onFiles([...(e.currentTarget.files ?? [])]);
                e.currentTarget.value = ""; // picking the same file again still counts
                sheet.current?.close();
              }}
            />
          </label>
        ))}
        <button type="button" onClick={() => sheet.current?.close()}>
          Close
        </button>
      </dialog>
    </>
  );
}
