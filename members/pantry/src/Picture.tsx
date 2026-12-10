// A product's picture, fetched with the secret (see api.ts), or a dark placeholder when it has none.
import { useEffect, useState, type JSX } from "react";
import { picture } from "./api.ts";

export function Picture({ path, secret }: { path: string | null; secret: string }): JSX.Element {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    if (path)
      picture(path, secret).then(
        (u) => {
          if (live) setUrl(u);
        },
        () => {
          if (live) setUrl(null);
        },
      );
    return () => {
      live = false;
    };
  }, [path, secret]);
  return url ? <img src={url} alt="" /> : <span className="none">no picture yet</span>;
}
