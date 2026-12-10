// The live socket as the phone uses it: open it with a ticket, time pings, and send and receive JSON and typed binary frames.
export type Closed = { code: number; reason: string };
export type Hello = { max: number; heartbeat: number };

/** The first byte of every binary frame, either way (switchboard/live/live.py has the same list). */
export const ECHO = 0; // the test screen's tone, sent back as it came
export const AUDIO = 1; // phone to PC: 100 ms of 16 kHz 16-bit mono
export const PICTURE = 2; // phone to PC: a JPEG
export const VOICE = 3; // PC to phone: [u32 answer id, little endian][a WAV]
export const WHOLE_PICTURE = 4; // PC to phone: [u8 id length][id][a JPEG], asked for with {type: "pic"}

export type Live = {
  hello: Hello;
  /** Milliseconds for one ping to come back as a pong. */
  ping(): Promise<number>;
  /** A binary frame: the type byte, then the bytes. */
  send(type: number, data: ArrayBuffer | Uint8Array): void;
  sendJson(message: Record<string, unknown>): void;
  /** Bytes buffered in the socket and not yet sent: a slow network shows here first. */
  buffered(): number;
  /** Called with every binary frame the PC sends: its type, and the bytes after it. */
  onBinary(fn: ((type: number, data: Uint8Array<ArrayBuffer>) => void) | null): void;
  /** Called with every JSON message but pongs; what arrived before it was set is delivered when it is. */
  onMessage(fn: ((message: Record<string, unknown>) => void) | null): void;
  closed: Promise<Closed>;
  close(): void;
};

const PING_TIMEOUT = 5000;

const asRecord = (x: unknown): Record<string, unknown> | null =>
  typeof x === "object" && x !== null ? Object.fromEntries(Object.entries(x)) : null;

function parse(text: string): Record<string, unknown> | null {
  try {
    return asRecord(JSON.parse(text));
  } catch {
    return null;
  }
}

/** The type byte, then the bytes. */
export function frame(type: number, data: ArrayBuffer | Uint8Array): Uint8Array<ArrayBuffer> {
  const bytes = new Uint8Array(1 + data.byteLength);
  bytes[0] = type;
  bytes.set(data instanceof Uint8Array ? data : new Uint8Array(data), 1);
  return bytes;
}

/** Opens the socket at this page's own host, so it follows whichever route the page was opened on. Resolves once the PC says hello. */
export function openLive(t: string): Promise<Live> {
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${scheme}//${location.host}/live/ws?t=${encodeURIComponent(t)}`);
  ws.binaryType = "arraybuffer";
  const pongs = new Map<number, () => void>();
  let binary: ((type: number, data: Uint8Array<ArrayBuffer>) => void) | null = null;
  let onJson: ((message: Record<string, unknown>) => void) | null = null;
  const early: Record<string, unknown>[] = []; // the PC's history can arrive in the same breath as its hello
  let nextId = 0;
  const closed = new Promise<Closed>((done) =>
    ws.addEventListener("close", (e) => done({ code: e.code, reason: e.reason })),
  );
  return new Promise((resolve, reject) => {
    ws.addEventListener("message", (e: MessageEvent<unknown>) => {
      if (e.data instanceof ArrayBuffer) {
        const bytes = new Uint8Array(e.data);
        binary?.(bytes[0] ?? -1, bytes.subarray(1));
        return;
      }
      const m = typeof e.data === "string" ? parse(e.data) : null;
      if (m?.["type"] === "pong" && typeof m["id"] === "number") pongs.get(m["id"])?.();
      else if (m && m["type"] !== "hello") {
        if (onJson) onJson(m);
        else early.push(m);
      }
      if (m?.["type"] === "hello") {
        const hello = { max: Number(m["max"]), heartbeat: Number(m["heartbeat"]) };
        resolve({
          hello,
          ping: () =>
            new Promise<number>((ok, fail) => {
              const id = ++nextId;
              const start = performance.now();
              const timer = setTimeout(() => {
                pongs.delete(id);
                fail(new Error("No pong within 5 seconds."));
              }, PING_TIMEOUT);
              pongs.set(id, () => {
                clearTimeout(timer);
                pongs.delete(id);
                ok(performance.now() - start);
              });
              ws.send(JSON.stringify({ type: "ping", id }));
            }),
          // A socket that has closed while a timer or an audio callback still holds it drops what it is given: the reconnect is already on its way.
          send: (type, data) => {
            if (ws.readyState === WebSocket.OPEN) ws.send(frame(type, data));
          },
          sendJson: (message) => {
            if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message));
          },
          buffered: () => ws.bufferedAmount,
          onBinary: (fn) => {
            binary = fn;
          },
          onMessage: (fn) => {
            onJson = fn;
            for (const queued of early.splice(0)) fn?.(queued);
          },
          closed,
          close: () => ws.close(),
        });
      }
    });
    // A socket that closes before it said hello was refused (a ticket gone, a wrong Origin) or the PC is gone: the browser can't say which.
    void closed.then(() =>
      reject(new Error("The socket didn't open: the ticket was refused, or the PC went away.")),
    );
  });
}

export const errorText = (e: unknown): string => (e instanceof Error ? e.message : String(e));

export function median(xs: number[]): number {
  const s = xs.toSorted((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? (s[mid] ?? 0) : ((s[mid - 1] ?? 0) + (s[mid] ?? 0)) / 2;
}

/** The PC's reason a session ended, in words. */
export function whyClosed(c: Closed): string {
  if (c.code === 4001) return "replaced by a newer live session";
  if (c.code === 1006) return "the connection dropped";
  if (c.code === 1009) return "a message was too big";
  return c.reason || `code ${c.code}`;
}

/** 440 Hz for about half a second, captured by the same pcm16 worklet the microphone uses: 16 kHz 16-bit mono, 100 ms a chunk. */
export async function captureTone(
  chunks: number,
  onChunk: (c: ArrayBuffer) => void,
): Promise<AudioContext> {
  const ctx = new AudioContext({ sampleRate: 16000 });
  await ctx.audioWorklet.addModule("/pcm16-worklet.js");
  const tone = new OscillatorNode(ctx, { frequency: 440 });
  const quiet = new GainNode(ctx, { gain: 0.2 });
  const node = new AudioWorkletNode(ctx, "pcm16");
  let got = 0;
  node.port.addEventListener("message", (e: MessageEvent<ArrayBuffer>) => {
    if (got++ < chunks) onChunk(e.data);
    if (got === chunks) tone.stop();
  });
  node.port.start();
  tone.connect(quiet).connect(node);
  tone.start();
  return ctx;
}

/** Plays 16 kHz 16-bit mono PCM on a context made by captureTone. Resolves when it has finished. */
export function playPcm16(ctx: AudioContext, pcm: ArrayBuffer): Promise<void> {
  const samples = new Int16Array(pcm);
  const buffer = ctx.createBuffer(1, samples.length, 16000);
  buffer.copyToChannel(
    Float32Array.from(samples, (x) => x / 0x8000),
    0,
  );
  const source = new AudioBufferSourceNode(ctx, { buffer });
  source.connect(ctx.destination);
  return new Promise((done) => {
    source.addEventListener("ended", () => done());
    source.start();
  });
}
