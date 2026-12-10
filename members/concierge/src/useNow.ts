import { useEffect, useState } from "react";

/** Redraws every 200 ms while a countdown is showing, the way the watch ticks its own. */
export function useNow(ticking: boolean): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const every = ticking ? setInterval(() => setNow(Date.now()), 200) : 0;
    return () => clearInterval(every);
  }, [ticking]);
  return now;
}
