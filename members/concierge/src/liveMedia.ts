// The phone's side of Live: the camera and what it sends, barcodes it can read itself, and the voice that speaks.
import { PICTURE, type Live } from "./live.ts";
import { none } from "./none.ts";
import type { Player } from "./speaker.ts";

export const SILENT_WAV =
  "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";

/** Starts audio in the tap that opened Live, which some browsers require before they will play anything later. */
export function primeAudio(): void {
  void new Audio(SILENT_WAV).play().catch(none);
}

export function startCamera(): Promise<MediaStream> {
  return navigator.mediaDevices.getUserMedia({
    video: {
      facingMode: { ideal: "environment" },
      width: { ideal: 1920 },
      height: { ideal: 1080 },
      frameRate: { ideal: 30 },
    },
  });
}

/** Why the browser said no, in words for the screen. */
export function whyDenied(what: "microphone" | "camera", e: unknown): string {
  const name = e instanceof DOMException ? e.name : "";
  if (name === "NotAllowedError" || name === "SecurityError")
    return `The ${what} is blocked. Allow it for this site in the browser's settings, then try again.`;
  if (name === "NotFoundError") return `This phone has no ${what} the browser can use.`;
  if (name === "NotReadableError") return `Another app is using the ${what}.`;
  return `The ${what} didn't start: ${e instanceof Error ? e.message : String(e)}`;
}

const PICTURES_EVERY_MS = 250;
const LONG_SIDE = 1280;

/** Sends a picture of the video four times a second while `wanted()` is true, never queuing behind a slow network or sending one the PC would refuse. Returns the stop. */
export function sendPictures(
  video: HTMLVideoElement,
  live: Live,
  wanted: () => boolean,
): () => void {
  const canvas = document.createElement("canvas");
  const g = canvas.getContext("2d");
  let busy = false;
  const every = setInterval(() => {
    if (busy || !g || !video.videoWidth || !wanted() || live.buffered() > 1_500_000) return;
    busy = true;
    const k = Math.min(1, LONG_SIDE / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = video.videoWidth * k;
    canvas.height = video.videoHeight * k;
    g.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(
      (blob) => {
        void (async () => {
          // Over the PC's limit, the socket would be closed: a picture that big is dropped instead.
          if (blob && blob.size + 1 <= live.hello.max && wanted()) {
            live.send(PICTURE, await blob.arrayBuffer());
          }
          busy = false;
        })();
      },
      "image/jpeg",
      0.75,
    );
  }, PICTURES_EVERY_MS);
  return () => clearInterval(every);
}

type Detector = {
  detect(source: HTMLVideoElement): Promise<{ format: string; rawValue: string }[]>;
};
type DetectorClass = {
  new (options: { formats: string[] }): Detector;
  getSupportedFormats(): Promise<string[]>;
};

const isDetectorClass = (x: unknown): x is DetectorClass =>
  typeof x === "function" && "getSupportedFormats" in x;

/** Reads barcodes and QR codes from the video on the phone itself, at full size, where the browser can; the PC reads the pictures too. Returns the stop. */
export function readCodes(video: HTMLVideoElement, live: Live, wanted: () => boolean): () => void {
  const Detector: unknown = Reflect.get(window, "BarcodeDetector");
  if (!isDetectorClass(Detector)) return none;
  let detector: Detector | null = null;
  let scanning = false;
  void Detector.getSupportedFormats().then((have) => {
    const formats = [
      "ean_13",
      "ean_8",
      "upc_a",
      "upc_e",
      "qr_code",
      "code_128",
      "data_matrix",
    ].filter((f) => have.includes(f));
    if (formats.length > 0) detector = new Detector({ formats });
  });
  const every = setInterval(() => {
    if (!detector || scanning || !video.videoWidth || !wanted()) return;
    scanning = true;
    void detector
      .detect(video)
      .then((found) => {
        for (const b of found) {
          const qr = b.format.includes("qr") || b.format === "data_matrix";
          live.sendJson({ type: "code", kind: qr ? "QR" : "barcode", text: b.rawValue });
        }
      })
      .catch(none)
      .finally(() => {
        scanning = false;
      });
  }, 110);
  return () => clearInterval(every);
}

/** Harper's WAV, or the phone's own voice, through the page's audio. */
export function browserPlayer(): Player {
  let playing: HTMLAudioElement | null = null;
  return {
    wav: (data) =>
      new Promise<void>((done) => {
        const url = URL.createObjectURL(new Blob([data], { type: "audio/wav" }));
        const audio = new Audio(url);
        playing = audio;
        const end = () => {
          URL.revokeObjectURL(url);
          done();
        };
        audio.addEventListener("ended", end, { once: true });
        audio.addEventListener("error", end, { once: true });
        audio.addEventListener("pause", end, { once: true });
        audio.play().catch(end);
      }),
    phone: (text) =>
      new Promise<void>((done) => {
        const say = new SpeechSynthesisUtterance(text);
        say.rate = 1.08;
        say.addEventListener("end", () => done(), { once: true });
        say.addEventListener("error", () => done(), { once: true });
        speechSynthesis.speak(say);
      }),
    stop: () => {
      playing?.pause();
      playing = null;
      speechSynthesis.cancel();
    },
  };
}
