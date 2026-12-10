// The scanner: the camera on top, the scanned product under it. The action picked for one scan sticks for the
// next, until you leave the scanner.
import { useEffect, useRef, useState, type JSX } from "react";
import { Act, type Action } from "./Act.tsx";
import { Camera } from "./Camera.tsx";
import { byBarcode, type Home, type Product } from "./api.ts";
import { NewThing } from "./NewThing.tsx";
import { detector } from "./scanner.ts";

const AGAIN_MS = 3000; // the same barcode held in view counts once; shown again after this long, it's a new scan

type Scanned = {
  n: number;
  code: string;
  product: Product | null;
  added?: { said: string; undo: string[] };
} | null;

export function Scanner({
  home,
  secret,
  onLeave,
}: {
  home: Home;
  secret: string;
  onLeave: () => void;
}): JSX.Element {
  const video = useRef<HTMLVideoElement>(null);
  const [trouble, setTrouble] = useState("");
  const [scanned, setScanned] = useState<Scanned>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [taking, setTaking] = useState(false); // a picture is being taken, so the scanner's camera is closed

  useEffect(() => {
    let timer = 0;
    let live = true;
    let last = { code: "", at: 0 };
    let n = 0;
    async function start() {
      const reader = await detector();
      const look = async () => {
        if (!live) return;
        const v = video.current;
        const found = v && v.readyState >= 2 ? await reader.detect(v).catch(() => []) : [];
        const code = found[0]?.rawValue ?? "";
        const now = Date.now();
        if (code && (code !== last.code || now - last.at > AGAIN_MS)) {
          const mine = ++n;
          navigator.vibrate?.(40);
          setTrouble("");
          byBarcode(code, secret).then(
            (product) => live && mine === n && setScanned({ n: mine, code, product }),
            (error: unknown) =>
              live && setTrouble(error instanceof Error ? error.message : String(error)),
          );
        }
        if (code) last = { code, at: now };
        timer = window.setTimeout(() => void look(), 150);
      };
      void look();
    }
    void start();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [secret]);

  return (
    <div className="scanner">
      {!taking && (
        <Camera video={video} onTrouble={setTrouble}>
          <span className="frame" aria-hidden="true" />
          <button type="button" className="close" onClick={onLeave}>
            ‹ Done scanning
          </button>
        </Camera>
      )}
      <div className="sheet">
        {trouble && <p role="alert">{trouble}</p>}
        {!scanned && !trouble && <p className="note">Point the camera at a barcode.</p>}
        {scanned && !scanned.product && (
          <NewThing
            key={scanned.n}
            code={scanned.code}
            places={home.places}
            secret={secret}
            onCamera={setTaking}
            onMade={(done, said) =>
              setScanned(
                (s) => s && { ...s, product: done.product, added: { said, undo: done.undo } },
              )
            }
          />
        )}
        {scanned?.product && (
          <Act
            key={scanned.n}
            product={scanned.product}
            places={home.places}
            secret={secret}
            action={action}
            onAction={setAction}
            onProduct={(product) => setScanned((s) => s && { ...s, product })}
            onCamera={setTaking}
            {...(scanned.added ? { added: scanned.added } : {})}
          />
        )}
      </div>
    </div>
  );
}
