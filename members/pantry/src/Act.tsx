// One product and what to do with it: Add, Use some or Move, each a tap or two, and Undo after every change.
// The scanner keeps the chosen action for the next scan; the product page starts with none.
import { useState, type JSX } from "react";
import {
  change,
  getProduct,
  newPicture,
  undo,
  LAST_PLACE,
  type Change,
  type Home,
  type Product,
} from "./api.ts";
import { TakePicture } from "./Camera.tsx";
import { Picture } from "./Picture.tsx";

export type Action = "add" | "use" | "move";
type Place = Home["places"][number];

const lastPlace = () => Number(localStorage.getItem(LAST_PLACE)) || null;
const QUARTERS = [
  { left: "0.75", label: "¾ left" },
  { left: "0.5", label: "½ left" },
  { left: "0.25", label: "¼ left" },
] as const;

type Props = {
  product: Product;
  places: Place[];
  secret: string;
  action: Action | null;
  onAction: (a: Action) => void;
  onProduct: (p: Product) => void;
  onCamera?: (taking: boolean) => void; // the scanner closes its camera while a picture is taken
  added?: { said: string; undo: string[] }; // a new thing just made and added, so it can be undone
};

export function Act(props: Props): JSX.Element {
  const { product, places, secret, action, onAction, onProduct } = props;
  const [from, setFrom] = useState<number | null>(null);
  const [done, setDone] = useState<{ said: string; undo: string[] } | null>(props.added ?? null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const name = (id: number) => places.find((p) => p.id === id)?.name ?? "somewhere";
  const here = product.places;
  const at = from ?? (here.length === 1 ? (here[0]?.placeId ?? null) : null);
  const counted = product.perPack !== null;

  async function run(c: Change, said: string, remember?: number) {
    setBusy(true);
    setNote("");
    try {
      const d = await change(product.id, c, secret);
      if (remember !== undefined) localStorage.setItem(LAST_PLACE, String(remember));
      setDone({ said, undo: d.undo });
      setFrom(null);
      onProduct(d.product);
    } catch (error) {
      setNote(error instanceof Error ? error.message : String(error));
    }
    setBusy(false);
  }

  async function takeBack(transactions: string[]) {
    setBusy(true);
    try {
      await undo(transactions, secret);
      setDone(null);
      setNote("Undone.");
      const now = await getProduct(product.id, secret);
      if (now) onProduct(now);
    } catch (error) {
      setNote(error instanceof Error ? error.message : String(error));
    }
    setBusy(false);
  }

  // Where it goes: the last place used first, then where it already lives, then the rest.
  const suggested = lastPlace() ?? here[0]?.placeId ?? null;
  const placeButtons = (skip: number | null, pick: (id: number) => void) => (
    <div className="choices">
      {[...places]
        .filter((p) => p.id !== skip)
        .toSorted((a, b) => Number(b.id === suggested) - Number(a.id === suggested))
        .map((p) => (
          <button
            key={p.id}
            type="button"
            className={p.id === suggested ? "suggested" : ""}
            data-last={p.id === lastPlace() ? "" : undefined}
            disabled={busy}
            onClick={() => pick(p.id)}
          >
            {p.name}
          </button>
        ))}
    </div>
  );
  const fromButtons = (
    <>
      <h3>From where?</h3>
      <div className="choices">
        {here.map((h) => (
          <button key={h.placeId} type="button" onClick={() => setFrom(h.placeId)}>
            {name(h.placeId)}
            {h.left && <small> · {h.left}</small>}
          </button>
        ))}
      </div>
    </>
  );

  function choices() {
    if (action === "add")
      return (
        <>
          <h3>{counted ? `Add a pack of ${product.perPack} to` : "Add one to"}</h3>
          {placeButtons(
            null,
            (id) => void run({ kind: "add", placeId: id }, `Added to ${name(id)}`, id),
          )}
        </>
      );
    if (action === "use") {
      if (at === null) return fromButtons;
      const amount = here.find((h) => h.placeId === at)?.amount ?? 0;
      const inHand = here.find((h) => h.placeId === at)?.inHand ?? 0;
      return (
        <>
          <h3>{counted ? "How many were eaten?" : "How much is left now?"}</h3>
          <div className="choices">
            {counted
              ? [1, 2]
                  .filter((n) => n < amount)
                  .map((n) => (
                    <button
                      key={n}
                      type="button"
                      disabled={busy}
                      onClick={() => void run({ kind: "use", placeId: at, pieces: n }, `Ate ${n}`)}
                    >
                      Ate {n}
                    </button>
                  ))
              : QUARTERS.filter((q) => Number(q.left) < inHand - 1e-9).map((q) => (
                  <button
                    key={q.left}
                    type="button"
                    disabled={busy}
                    onClick={() => void run({ kind: "use", placeId: at, left: q.left }, q.label)}
                  >
                    {q.label}
                  </button>
                ))}
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run({ kind: "use", placeId: at, left: "0" }, counted ? "All gone" : "Gone")
              }
            >
              {counted ? "All gone" : "Gone"}
            </button>
          </div>
        </>
      );
    }
    if (action === "move") {
      if (at === null) return fromButtons;
      return (
        <>
          <h3>Move from {name(at)} to</h3>
          {placeButtons(
            at,
            (id) => void run({ kind: "move", from: at, to: id }, `Moved to ${name(id)}`, id),
          )}
        </>
      );
    }
    return null;
  }

  return (
    <section className="act" aria-label={product.name}>
      <div className="product">
        <span className="photo">
          <Picture path={product.picture} secret={secret} />
          <NewPicture {...props} onNote={setNote} />
        </span>
        <div>
          <h2>{product.name}</h2>
          {product.size !== "" && <p className="note">{product.size}</p>}
          {here.length === 0 ? (
            <p className="note">None left</p>
          ) : (
            here.map((h) => (
              <p key={h.placeId}>
                {name(h.placeId)}
                {h.left && ` · ${h.left}`}
              </p>
            ))
          )}
        </div>
      </div>
      {done && (
        <output className="done">
          ✓ {done.said}
          <button type="button" disabled={busy} onClick={() => void takeBack(done.undo)}>
            Undo
          </button>
        </output>
      )}
      <div className="actions">
        {(["add", "use", "move"] as const).map((a) => (
          <button
            key={a}
            type="button"
            aria-pressed={action === a}
            disabled={a !== "add" && here.length === 0}
            onClick={() => {
              setFrom(null);
              onAction(a);
            }}
          >
            {a === "add" ? "Add" : a === "use" ? "Use some" : "Move"}
          </button>
        ))}
      </div>
      {choices()}
      <p role="alert" className="note">
        {note}
      </p>
    </section>
  );
}

/** A better picture, taken now with pantry's own camera (it has the flashlight), replaces the product's picture. */
function NewPicture({
  product,
  secret,
  onProduct,
  onNote,
  onCamera,
}: Pick<Props, "product" | "secret" | "onProduct" | "onCamera"> & {
  onNote: (s: string) => void;
}): JSX.Element {
  const [taking, setTaking] = useState(false);
  const [busy, setBusy] = useState(false);
  function take(on: boolean) {
    setTaking(on);
    onCamera?.(on);
  }
  async function keep(photo: Blob) {
    take(false);
    setBusy(true);
    onNote("Saving the picture…");
    try {
      onProduct(await newPicture(product.id, photo, secret));
      onNote("Picture saved.");
    } catch (error) {
      onNote(error instanceof Error ? error.message : String(error));
    }
    setBusy(false);
  }
  return (
    <>
      <button type="button" className="retake" disabled={busy} onClick={() => take(true)}>
        📷 {product.picture ? "New picture" : "Add picture"}
      </button>
      {taking && <TakePicture onPhoto={(p) => void keep(p)} onCancel={() => take(false)} />}
    </>
  );
}
