// The live socket for one visit to a screen: a ticket, then the socket, and why not when it fails. With `keep`, a dropped socket is dialled again with a new ticket.
import { useEffect, useRef, useState } from "react";
import { errorText, openLive, whyClosed, type Live } from "./live.ts";
import type { Switchboard } from "./switchboard.ts";

export type Conn =
  | { kind: "connecting" }
  | { kind: "open"; info: string; socket: Live }
  | { kind: "closed"; why: string };

type Options = {
  /** Dial again after a drop, while the page is in view. Not after a refused secret, or a newer session pushing this one out. */
  keep?: boolean;
  /** Called with each socket as it opens, before anything it sends is lost. */
  onOpen?: (live: Live) => void;
};

const REPLACED = 4001;
const FIRST_WAIT = 500;
const LAST_WAIT = 8000;

export function useLive(
  sb: Switchboard,
  { keep = false, onOpen }: Options = {},
): {
  conn: Conn;
  live: { current: Live | null };
  retry: () => void;
} {
  const live = useRef<Live | null>(null);
  const attempt = useRef(0); // a socket that opens after a newer try, or after leaving, is closed, not used
  const wait = useRef(FIRST_WAIT);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const opened = useRef(onOpen);
  useEffect(() => {
    opened.current = onOpen; // the newest, so a socket that opens later calls what the screen has now
  });
  const [conn, setConn] = useState<Conn>({ kind: "connecting" });

  function hangUp() {
    attempt.current++;
    clearTimeout(timer.current);
    live.current?.close();
    live.current = null;
  }

  const dial = async (): Promise<void> => {
    hangUp();
    const mine = attempt.current;
    /** Shows why it ended, and when that is a drop that may mend, tries again shortly. */
    const ended = (why: string, mends: boolean) => {
      if (mine !== attempt.current) return;
      if (!(keep && mends)) {
        setConn({ kind: "closed", why });
        return;
      }
      setConn({ kind: "connecting" });
      timer.current = setTimeout(() => void dial(), wait.current);
      wait.current = Math.min(wait.current * 2, LAST_WAIT);
    };
    const t = await sb.ticket();
    if (mine !== attempt.current) return;
    if (t.kind !== "ok") {
      const why =
        t.kind === "refused"
          ? "The secret was refused."
          : t.kind === "offline"
            ? "PC offline: the door answered, but the PC didn't."
            : t.why;
      ended(why, t.kind !== "refused");
      return;
    }
    try {
      const socket = await openLive(t.t);
      if (mine !== attempt.current) {
        socket.close();
        return;
      }
      live.current = socket;
      wait.current = FIRST_WAIT;
      opened.current?.(socket);
      setConn({
        kind: "open",
        socket,
        info: `Connected to the PC. It takes messages up to ${socket.hello.max / 1000} kB and pings every ${socket.hello.heartbeat} s.`,
      });
      void socket.closed.then((c) => ended(`Closed: ${whyClosed(c)}.`, c.code !== REPLACED));
    } catch (e) {
      ended(errorText(e), true);
    }
  };

  useEffect(() => {
    // oxlint-disable-next-line react/set-state-in-effect -- the first setState comes after the ticket is fetched
    void dial();
    const visibility = () => {
      if (!keep) return;
      if (document.hidden) {
        hangUp(); // a page that isn't in view isn't listening: the PC keeps the conversation
      } else if (!live.current) {
        wait.current = FIRST_WAIT;
        setConn({ kind: "connecting" });
        void dial();
      }
    };
    document.addEventListener("visibilitychange", visibility);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      hangUp();
    };
    // oxlint-disable-next-line react/exhaustive-effect-dependencies, react-hooks/exhaustive-deps -- once per visit to the screen
  }, []);

  return {
    conn,
    live,
    retry: () => {
      wait.current = FIRST_WAIT;
      setConn({ kind: "connecting" });
      void dial();
    },
  };
}
