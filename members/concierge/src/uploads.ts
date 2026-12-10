// Sends a photo or video to switchboard in pieces, carrying on by itself after a lost signal.
const PIECE = 4_000_000; // a lost piece is at most this much to send again
const PIECE_TIMEOUT_MS = 150_000; // a piece still gets through at 0.3 Mbps
export const MAX_BYTES = 1_000_000_000; // one message's files together; switchboard refuses more
export const MAX_FILES = 50;

export type Progress = {
  have: number;
  state: "queued" | "uploading" | "waiting" | "done" | "failed";
  error: string;
};
export type Upload = {
  id: string;
  /** True once switchboard has all of it; false if it failed or was cancelled. */
  finished: Promise<boolean>;
  cancel(): void;
};

type Result = { kind: "ok"; have: number } | { kind: "refused"; why: string } | { kind: "lost" };

function outcome(status: number, text: string): Result {
  if (status === 200) {
    try {
      const body: unknown = JSON.parse(text);
      if (
        typeof body === "object" &&
        body !== null &&
        "have" in body &&
        typeof body.have === "number"
      )
        return { kind: "ok", have: body.have };
    } catch {
      // "PC offline" comes with a 200, for the watch
    }
    return { kind: "lost" };
  }
  if (status === 507 || (status >= 400 && status < 500)) return { kind: "refused", why: text };
  return { kind: "lost" };
}

/** Waits, or less when the signal comes back. */
function pause(ms: number): Promise<void> {
  return new Promise((ok) => {
    const done = () => {
      clearTimeout(timer);
      removeEventListener("online", done);
      ok();
    };
    const timer = setTimeout(done, ms);
    addEventListener("online", done);
  });
}

let queue: Promise<unknown> = Promise.resolve(); // one file at a time: they share the same signal

export function startUpload(secret: string, file: File, changed: (p: Progress) => void): Upload {
  const id = crypto.randomUUID().replaceAll("-", "");
  const stopped = new AbortController();
  let inFlight: XMLHttpRequest | null = null;

  function open(path: string): XMLHttpRequest {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    xhr.setRequestHeader("Authorization", `Bearer ${secret}`);
    xhr.setRequestHeader("X-Media-Id", id);
    return xhr;
  }

  function sendPiece(offset: number, body: ArrayBuffer): Promise<Result> {
    return new Promise((ok) => {
      const xhr = open("/media");
      inFlight = xhr;
      xhr.timeout = PIECE_TIMEOUT_MS;
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.setRequestHeader("X-Media-Offset", String(offset));
      xhr.setRequestHeader("X-Media-Size", String(file.size));
      xhr.upload.addEventListener("progress", (e) =>
        changed({ have: offset + e.loaded, state: "uploading", error: "" }),
      );
      xhr.addEventListener("load", () => ok(outcome(xhr.status, xhr.responseText)));
      for (const lost of ["error", "timeout", "abort"])
        xhr.addEventListener(lost, () => ok({ kind: "lost" }));
      xhr.send(body);
    });
  }

  async function run(): Promise<boolean> {
    let have = 0;
    let tries = 0;
    const fail = (error: string): boolean => {
      changed({ have, state: "failed", error });
      return false;
    };
    if (file.size === 0) return fail("Empty file");
    while (have < file.size && !stopped.signal.aborted) {
      let body: ArrayBuffer;
      try {
        body = await file.slice(have, have + PIECE).arrayBuffer();
      } catch {
        return fail("Couldn't read it");
      }
      if (stopped.signal.aborted) break;
      const r = await sendPiece(have, body);
      if (stopped.signal.aborted) break;
      if (r.kind === "refused") return fail(r.why || "Refused");
      if (r.kind === "ok" && r.have !== have) {
        ({ have } = r);
        tries = 0;
        changed({ have, state: "uploading", error: "" });
      } else {
        changed({ have, state: "waiting", error: "" });
        await pause(Math.min(1000 * 2 ** tries++, 15_000));
      }
    }
    if (stopped.signal.aborted) return false;
    changed({ have, state: "done", error: "" });
    return true;
  }

  const finished = queue.then(run);
  queue = finished;
  return {
    id,
    finished,
    cancel: () => {
      stopped.abort();
      inFlight?.abort();
      open("/media/remove").send(); // what's lost here is dropped after a day
    },
  };
}
