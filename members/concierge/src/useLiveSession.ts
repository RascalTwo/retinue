// One visit to the Live screen: the socket, the microphone, the camera, the voice, and the conversation the PC keeps, as one thing the screen can show.
import { useEffect, useReducer, useRef, useState } from "react";
import { AUDIO, VOICE, WHOLE_PICTURE, type Live } from "./live.ts";
import { browserPlayer, readCodes, sendPictures, startCamera, whyDenied } from "./liveMedia.ts";
import { empty, messageSchema, reduce, type View } from "./liveState.ts";
import { none } from "./none.ts";
import { record } from "./recorder.ts";
import { makeSpeaker } from "./speaker.ts";
import type { Switchboard } from "./switchboard.ts";
import { useLive, type Conn } from "./useLive.ts";

export type Media =
  | { kind: "starting" }
  | { kind: "on" }
  | { kind: "off" }
  | { kind: "failed"; why: string };

export type LiveSession = {
  view: View;
  conn: Conn;
  retry: () => void;
  mic: Media;
  camera: Media;
  stream: MediaStream | null;
  setVideo: (v: HTMLVideoElement | null) => void;
  micOn: boolean;
  camOn: boolean;
  /** The PC is busy with something else: no camera, voice only, until it is free. */
  busy: boolean;
  toggleMic: () => void;
  toggleCamera: () => void;
  /** Asks for the microphone again, after it was refused. */
  askAgain: () => void;
  dismissCode: () => void;
  /** False when there is no open socket to send on: the text isn't lost then. */
  typed: (text: string) => boolean;
  remove: (id: string) => void;
  /** Sends a request that was held: unsure, hard to undo (the tap), too old, or not delivered. */
  send: (id: string) => void;
  /** "Keep pictures": pictures sent with a request are kept like any upload, not private files. Remembered on this phone. */
  keepPictures: boolean;
  setKeepPictures: (on: boolean) => void;
  startOver: () => void;
  /** The whole picture for a thumbnail, as an object URL; null when the PC no longer has it. */
  wholePicture: (id: string) => Promise<string | null>;
};

const WHOLE_PICTURE_WAIT_MS = 8000;
const KEEP_KEY = "live.keepPictures";

function savedKeep(): boolean {
  try {
    return localStorage.getItem(KEEP_KEY) === "1";
  } catch {
    return false; // storage blocked: private, the safe way round
  }
}

export function useLiveSession(sb: Switchboard): LiveSession {
  const [view, dispatch] = useReducer(reduce, empty);
  const speaking = useRef<(on: boolean) => void>(none); // tells the PC when the phone is talking, so it takes more to talk over it
  // oxlint-disable-next-line react/refs -- read when the phone starts or stops talking, never while rendering
  const [speaker] = useState(() => makeSpeaker(browserPlayer(), (on) => speaking.current(on)));
  const whole = useRef(new Map<string, (url: string | null) => void>());
  const micOn = useRef(true); // read by what runs on a timer or an audio callback, which mustn't wait for a render to be told "off"
  const camOn = useRef(true);
  const wasBusy = useRef(false); // the last status's word, to see the moment the PC is free again
  const [camWanted, setCamWanted] = useState(true);
  const [mic, setMic] = useState<Media>({ kind: "starting" });
  const [camera, setCamera] = useState<Media>({ kind: "starting" });
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [video, setVideo] = useState<HTMLVideoElement | null>(null);
  const [tries, setTries] = useState(0); // bumped to ask for the microphone again
  const [keepPictures, setKeep] = useState(savedKeep);
  const keep = useRef(keepPictures); // read when a socket opens, which mustn't wait for a render

  function onOpen(socket: Live) {
    socket.onMessage((raw) => {
      const parsed = messageSchema.safeParse(raw);
      if (!parsed.success) return;
      const m = parsed.data;
      dispatch(m);
      if (m.type === "answer" && m.say !== undefined && !document.hidden)
        speaker.expect(m.say, m.text);
      if (m.type === "voice") speaker.phoneVoice(m.id);
      if (m.type === "hush") speaker.hush(); // they started talking
      if (m.type === "pic") whole.current.get(m.id)?.(null);
      if (m.type === "status" && !m.busy && wasBusy.current)
        socket.sendJson({ type: "camera", on: camOn.current }); // the PC ignores the camera while busy: say what it was once it is free
      if (m.type === "status") wasBusy.current = m.busy;
      if (m.type === "seen") navigator.vibrate?.(60);
      if (m.type === "problem") setTimeout(() => dispatch({ type: "dismiss-problem" }), 6000);
    });
    socket.onBinary((type, data) => {
      if (type === VOICE && data.length > 4) {
        const id = new DataView(data.buffer, data.byteOffset).getUint32(0, true);
        speaker.audio(id, data.subarray(4));
      } else if (type === WHOLE_PICTURE && data.length > 1) {
        const n = data[0] ?? 0;
        const id = new TextDecoder().decode(data.subarray(1, 1 + n));
        const jpeg = new Blob([data.subarray(1 + n)], { type: "image/jpeg" });
        whole.current.get(id)?.(URL.createObjectURL(jpeg));
      }
    });
    socket.sendJson({ type: "camera", on: camOn.current }); // before any picture: the PC starts out believing it is on
    socket.sendJson({ type: "keeppics", on: keep.current }); // the PC forgets it with the socket: private unless told
  }

  const { conn, live, retry } = useLive(sb, { keep: true, onOpen });
  useEffect(() => {
    speaking.current = (on) => live.current?.sendJson({ type: "speaking", on });
  }, [live]);

  // The microphone: asked for when Live opens, and kept until it ends.
  useEffect(() => {
    let stop: (() => Promise<void>) | null = null;
    let gone = false;
    record((chunk) => {
      if (micOn.current) live.current?.send(AUDIO, chunk);
    })
      .then((s) => {
        if (gone) void s();
        else {
          stop = s;
          setMic({ kind: micOn.current ? "on" : "off" });
        }
      })
      .catch((e: unknown) => setMic({ kind: "failed", why: whyDenied("microphone", e) }));
    return () => {
      gone = true;
      void stop?.();
    };
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- asked for again only when `tries` changes; `live` is a stable ref
  }, [tries, live]);

  // The camera. Off means the stream is stopped, by the user or because the PC is busy.
  const busy = view.busy;
  const camRun = camWanted && !busy;
  useEffect(() => {
    if (!camRun) return none;
    let gone = false;
    let opened: MediaStream | null = null;
    startCamera()
      .then((s) => {
        if (gone) {
          for (const t of s.getTracks()) t.stop();
        } else {
          opened = s;
          setStream(s);
          setCamera({ kind: "on" });
        }
      })
      .catch((e: unknown) => {
        camOn.current = false; // voice only, and the PC knows
        live.current?.sendJson({ type: "camera", on: false });
        setCamWanted(false);
        setCamera({ kind: "failed", why: whyDenied("camera", e) });
      });
    return () => {
      gone = true;
      for (const t of opened?.getTracks() ?? []) t.stop();
      setStream(null);
    };
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- `live` is a stable ref, read when the camera fails; `camRun` is what restarts it
  }, [camRun]);

  useEffect(() => {
    // oxlint-disable-next-line react/immutability -- a DOM element's property, set once the stream is there
    if (video) video.srcObject = stream;
  }, [video, stream]);

  // Pictures and codes go while the camera is on and the socket is open.
  const socket = conn.kind === "open" ? conn.socket : null;
  useEffect(() => {
    if (!video || !stream || !socket) return none;
    const wanted = () => camOn.current && !document.hidden;
    const stopPictures = sendPictures(video, socket, wanted);
    const stopCodes = readCodes(video, socket, wanted);
    return () => {
      stopPictures();
      stopCodes();
    };
  }, [video, stream, socket]);

  // The screen stays on while talking; it is asked for again each time the page comes back, because hiding the page releases it. A page put away stops talking.
  useEffect(() => {
    let lock: WakeLockSentinel | null = null;
    const ask = () => {
      if (document.hidden) speaker.hush();
      else if ("wakeLock" in navigator)
        navigator.wakeLock
          .request("screen")
          .then((l) => {
            lock = l;
          })
          .catch(none);
    };
    ask();
    document.addEventListener("visibilitychange", ask);
    return () => {
      document.removeEventListener("visibilitychange", ask);
      void lock?.release();
    };
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- `speaker` is made once
  }, []);

  useEffect(
    () => () => {
      speaker.hush();
    },
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- `speaker` is made once
    [],
  );

  return {
    view,
    conn,
    retry,
    mic,
    camera: busy ? { kind: "off" } : camera,
    stream,
    setVideo,
    micOn: mic.kind === "on",
    camOn: !busy && (camera.kind === "on" || camera.kind === "starting"),
    busy,
    toggleMic: () => {
      micOn.current = !micOn.current;
      setMic((m) => (m.kind === "failed" ? m : { kind: micOn.current ? "on" : "off" }));
    },
    toggleCamera: () => {
      if (busy) return; // the button is disabled; this is the same rule for anything else that calls it
      camOn.current = !camOn.current;
      live.current?.sendJson({ type: "camera", on: camOn.current }); // before anything else: off drops pictures at once
      setCamera({ kind: camOn.current ? "starting" : "off" });
      setCamWanted(camOn.current);
    },
    askAgain: () => {
      setMic({ kind: "starting" });
      setTries((n) => n + 1);
    },
    dismissCode: () => dispatch({ type: "dismiss-code" }),
    typed: (text) => {
      if (!live.current) return false;
      live.current.sendJson({ type: "typed", text });
      return true;
    },
    remove: (id) => live.current?.sendJson({ type: "remove", id }),
    send: (id) => live.current?.sendJson({ type: "send", id }),
    keepPictures,
    setKeepPictures: (on) => {
      keep.current = on;
      setKeep(on);
      live.current?.sendJson({ type: "keeppics", on });
      try {
        localStorage.setItem(KEEP_KEY, on ? "1" : "0");
      } catch {
        // storage blocked: it holds until the page closes
      }
    },
    startOver: () => {
      speaker.hush();
      live.current?.sendJson({ type: "fresh" });
    },
    wholePicture: (id) =>
      new Promise((done) => {
        const timer = setTimeout(() => done(null), WHOLE_PICTURE_WAIT_MS);
        whole.current.set(id, (url) => {
          clearTimeout(timer);
          whole.current.delete(id);
          done(url);
        });
        live.current?.sendJson({ type: "pic", id });
      }),
  };
}
