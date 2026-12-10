// Pantry's home screen: search on top, a picture tile per place, then Everything; a place opens a big-picture grid.
import { useEffect, useState, useSyncExternalStore, type JSX } from "react";
import { Act, type Action } from "./Act.tsx";
import { getHome, getProduct, Refused, type Home, type Product, type Thing } from "./api.ts";
import { Picture } from "./Picture.tsx";
import { Scanner } from "./Scanner.tsx";

const SECRET_KEY = "pantry-secret";

const onHash = (change: () => void) => {
  addEventListener("hashchange", change);
  return () => removeEventListener("hashchange", change);
};

export function App(): JSX.Element {
  const [secret, setSecret] = useState(() => localStorage.getItem(SECRET_KEY));
  if (!secret) return <SecretForm onSaved={setSecret} />;
  return (
    <Browse
      secret={secret}
      onForget={() => {
        localStorage.removeItem(SECRET_KEY);
        setSecret(null);
      }}
    />
  );
}

function SecretForm({ onSaved }: { onSaved: (s: string) => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  return (
    <main className="secret">
      <h1>Pantry</h1>
      <p className="note">Paste pantry&rsquo;s secret once; this phone keeps it.</p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const s = value.trim();
          getHome(s).then(
            () => {
              localStorage.setItem(SECRET_KEY, s);
              onSaved(s);
            },
            (error_: unknown) =>
              setError(
                error_ instanceof Refused
                  ? "That secret was refused."
                  : "Pantry didn't answer. Try again.",
              ),
          );
        }}
      >
        <label>
          Secret
          <input
            type="password"
            autoComplete="current-password"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            required
          />
        </label>
        <button type="submit">Save</button>
        <p role="alert">{error}</p>
      </form>
    </main>
  );
}

type Load =
  | { kind: "loading" }
  | { kind: "failed"; message: string }
  | { kind: "ready"; home: Home };

function useHome(secret: string, hash: string, onRefused: () => void) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  useEffect(() => {
    let live = true;
    const fetchHome = () =>
      getHome(secret).then(
        (home) => {
          if (live) setLoad({ kind: "ready", home });
        },
        (error: unknown) => {
          if (!live) return;
          if (error instanceof Refused) onRefused();
          else
            setLoad({
              kind: "failed",
              message: error instanceof Error ? error.message : String(error),
            });
        },
      );
    void fetchHome();
    // Coming back to the app, or to this screen from the scanner, shows what changed meanwhile.
    const onVisible = () => {
      if (document.visibilityState === "visible") void fetchHome();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [secret, hash, onRefused]); // oxlint-disable-line react/exhaustive-effect-dependencies -- hash: reload on every move between screens
  return { load, retry: () => location.reload() };
}

function Browse({ secret, onForget }: { secret: string; onForget: () => void }) {
  const hash = useSyncExternalStore(onHash, () => location.hash);
  const { load, retry } = useHome(secret, hash, onForget);
  const [query, setQuery] = useState("");
  if (load.kind === "ready" && hash === "#scan")
    return <Scanner home={load.home} secret={secret} onLeave={goHome} />;
  const productId = /^#product=(?<id>\d+)$/u.exec(hash)?.groups?.["id"];
  if (load.kind === "ready" && productId)
    return <ProductPage id={Number(productId)} home={load.home} secret={secret} />;
  const count = load.kind === "ready" ? load.home.things.length : 0;
  return (
    <>
      <header>
        <input
          type="search"
          aria-label="Search"
          placeholder={count ? `Search ${count} things…` : "Search…"}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </header>
      <main>
        {load.kind === "loading" && <p className="note">Loading…</p>}
        {load.kind === "failed" && (
          <div className="note" role="alert">
            <p>{load.message}</p>
            <button type="button" onClick={retry}>
              Try again
            </button>
          </div>
        )}
        {load.kind === "ready" && (
          <View home={load.home} hash={hash} query={query} secret={secret} />
        )}
      </main>
      {load.kind === "ready" && (
        <a href="#scan" onClick={leaveHome} className="scan">
          Scan
        </a>
      )}
      <footer>
        <button type="button" className="link" onClick={onForget}>
          Forget secret
        </button>
      </footer>
    </>
  );
}

function View({
  home,
  hash,
  query,
  secret,
}: {
  home: Home;
  hash: string;
  query: string;
  secret: string;
}) {
  const q = query.trim().toLowerCase();
  if (q) {
    const found = home.things.filter((t) => t.name.toLowerCase().includes(q));
    return (
      <Grid
        title={found.length > 0 ? `${found.length} found` : `Nothing called “${query.trim()}”`}
        things={found}
        home={home}
        secret={secret}
        showPlace
      />
    );
  }
  if (hash === "#all")
    return (
      <Grid title="Everything" things={home.things} home={home} secret={secret} showPlace back />
    );
  const place = home.places.find((p) => hash === `#place=${p.id}`);
  if (place)
    return (
      <Grid
        title={place.name}
        things={home.things.filter((t) => t.placeId === place.id)}
        home={home}
        secret={secret}
        back
      />
    );
  return <Places home={home} secret={secret} />;
}

// The in-page back goes back in history when the app got here itself, so the phone's back gesture stays in step.
let cameFromHome = false;
const goHome = () => (cameFromHome ? history.back() : location.replace("#"));
const leaveHome = () => {
  cameFromHome = true;
};

function Places({ home, secret }: { home: Home; secret: string }) {
  return (
    <>
      <h2>Places</h2>
      <ul className="places">
        {home.places.map((p) => {
          const inside = home.things.filter((t) => t.placeId === p.id);
          const shown = [
            ...inside.filter((t) => t.picture),
            ...inside.filter((t) => !t.picture),
          ].slice(0, 4);
          return (
            <li key={p.id}>
              <a href={`#place=${p.id}`} onClick={leaveHome} className="place">
                {shown.length > 0 && (
                  <span className="mosaic" aria-hidden="true">
                    {shown.map((t) => (
                      <Picture key={t.id} path={t.picture} secret={secret} />
                    ))}
                  </span>
                )}
                <span className="label">
                  {p.name}
                  <small>{inside.length > 0 ? things(inside.length) : "empty"}</small>
                </span>
              </a>
            </li>
          );
        })}
      </ul>
      <a href="#all" onClick={leaveHome} className="everything">
        Everything · {things(home.things.length)} ›
      </a>
    </>
  );
}

const things = (n: number) => (n === 1 ? "1 thing" : `${n} things`);

type GridProps = {
  title: string;
  things: Thing[];
  home: Home;
  secret: string;
  showPlace?: boolean;
  back?: boolean;
};

function Grid({ title, things: shown, home, secret, showPlace = false, back = false }: GridProps) {
  return (
    <>
      {back && (
        <button type="button" className="back" onClick={goHome}>
          ‹ Places
        </button>
      )}
      <h2>{title}</h2>
      {shown.length === 0 && back && <p className="note">Nothing here.</p>}
      <ul className="grid">
        {shown.map((t) => (
          <li key={t.id}>
            <a href={`#product=${t.productId}`} onClick={leaveHome} className="thing">
              <span className="photo">
                <Picture path={t.picture} secret={secret} />
                {t.left && <span className="left">{t.left}</span>}
              </span>
              <span className="label">
                {t.name}
                <small>
                  {[t.size, showPlace ? home.places.find((p) => p.id === t.placeId)?.name : ""]
                    .filter(Boolean)
                    .join(" · ")}
                </small>
              </span>
            </a>
          </li>
        ))}
      </ul>
    </>
  );
}

/** A product tapped in a grid: the same choices as after a scan. */
function ProductPage({ id, home, secret }: { id: number; home: Home; secret: string }) {
  const [product, setProduct] = useState<Product | null | "missing">(null);
  const [action, setAction] = useState<Action | null>(null);
  useEffect(() => {
    let live = true;
    getProduct(id, secret).then(
      (p) => {
        if (live) setProduct(p ?? "missing");
      },
      () => {
        if (live) setProduct("missing");
      },
    );
    return () => {
      live = false;
    };
  }, [id, secret]);
  return (
    <main>
      <button type="button" className="back" onClick={goHome}>
        ‹ Back
      </button>
      {product === null && <p className="note">Loading…</p>}
      {product === "missing" && <p className="note">Pantry couldn&rsquo;t find that one.</p>}
      {product && product !== "missing" && (
        <Act
          product={product}
          places={home.places}
          secret={secret}
          action={action}
          onAction={setAction}
          onProduct={setProduct}
        />
      )}
    </main>
  );
}
