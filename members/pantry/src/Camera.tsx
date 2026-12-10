// The phone's back camera in a box, with its flashlight as a button. Used by the scanner and by taking a picture;
// only one is open at a time, so the scanner closes its own while a picture is taken.
import { useEffect, useRef, useState, type JSX, type ReactNode, type RefObject } from "react";

// The flashlight constraint (W3C Image Capture), not yet in TypeScript's DOM types.
declare global {
  interface MediaTrackSettings {
    torch?: boolean;
  }
  interface MediaTrackConstraintSet {
    torch?: ConstrainBoolean;
  }
}

export function Camera({
  video,
  onTrouble,
  children,
}: {
  video: RefObject<HTMLVideoElement | null>;
  onTrouble: (said: string) => void;
  children?: ReactNode;
}): JSX.Element {
  const [light, setLight] = useState<boolean | null>(null); // null: no camera yet
  const track = useRef<MediaStreamTrack | null>(null);

  useEffect(() => {
    let stream: MediaStream | null = null;
    let live = true;
    async function open() {
      stream?.getTracks().forEach((t) => t.stop());
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          // Big enough for a product's picture; the barcode reader copes with it too.
          video: { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1080 } },
          audio: false,
        });
      } catch {
        onTrouble(
          "The camera is blocked. Allow it for this site in Chrome's settings, then come back.",
        );
        return;
      }
      const v = video.current;
      if (!live || !v) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      v.srcObject = stream;
      await v.play().catch(() => null);
      track.current = stream.getVideoTracks()[0] ?? null;
      setLight(track.current ? false : null);
    }
    // Android can take the camera back while the app is in the background; coming back, open it again.
    const onVisible = () => {
      if (document.visibilityState === "visible" && track.current?.readyState === "ended")
        void open();
    };
    document.addEventListener("visibilitychange", onVisible);
    void open();
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", onVisible);
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, [video, onTrouble]);

  // Always offered: Android Chrome can report the torch late, and an advanced constraint it can't meet is
  // ignored without an error, so the camera's own settings afterwards say whether the light really changed.
  async function switchLight(on: boolean) {
    const t = track.current;
    if (!t) return;
    await t.applyConstraints({ advanced: [{ torch: on }] }).catch(() => null);
    if (t.getSettings().torch === on) {
      setLight(on);
      return;
    }
    const offers = Object.keys(t.getCapabilities?.() ?? {}).join(", ");
    onTrouble(
      `The flashlight didn't ${on ? "come on" : "go off"}. Camera: ${t.label || "unnamed"}; it offers: ${offers || "nothing"}.`,
    );
  }

  return (
    <div className="camera">
      <video ref={video} muted playsInline aria-label="Camera" />
      {children}
      {light !== null && (
        <button
          type="button"
          className="light"
          aria-pressed={light}
          onClick={() => void switchLight(!light)}
        >
          🔦 Light
        </button>
      )}
    </div>
  );
}

/** Takes a picture with the camera above: a full-screen view with the light, the shutter, and Cancel. */
export function TakePicture({
  onPhoto,
  onCancel,
}: {
  onPhoto: (photo: Blob) => void;
  onCancel: () => void;
}): JSX.Element {
  const video = useRef<HTMLVideoElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const [trouble, setTrouble] = useState("");
  useEffect(() => dialog.current?.showModal(), []);
  async function snap() {
    const v = video.current;
    if (!v || v.readyState < 2) return;
    // Exactly what the 3:4 view showed: the middle of the frame.
    const w = Math.min(v.videoWidth, (v.videoHeight * 3) / 4);
    const h = Math.min(v.videoHeight, (v.videoWidth * 4) / 3);
    const canvas = new OffscreenCanvas(w, h);
    canvas
      .getContext("2d")
      ?.drawImage(v, (v.videoWidth - w) / 2, (v.videoHeight - h) / 2, w, h, 0, 0, w, h);
    onPhoto(await canvas.convertToBlob({ type: "image/jpeg", quality: 0.92 }));
  }
  return (
    // Android's back button closes a modal dialog: that's Cancel.
    <dialog
      ref={dialog}
      className="taker"
      aria-label="Take a picture"
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
    >
      <Camera video={video} onTrouble={setTrouble}>
        <button type="button" className="close" onClick={onCancel}>
          ‹ Cancel
        </button>
      </Camera>
      {trouble && <p role="alert">{trouble}</p>}
      <button type="button" className="shutter" onClick={() => void snap()}>
        Take picture
      </button>
    </dialog>
  );
}
