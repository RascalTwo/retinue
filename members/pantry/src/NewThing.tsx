// A barcode Grocy doesn't know yet: pantry looks it up and fills in one card (name, size, pieces in a pack, where it
// goes). Tapping the place makes the product in Grocy, with its barcode and picture, and adds one there. When the
// lookups didn't find all of it, a photo of the label fills it in instead (read on the PC) and becomes its picture.
import { useCallback, useEffect, useState, type JSX } from "react";
import {
  LAST_PLACE,
  lookUp,
  makeNew,
  readLabel,
  type Done,
  type Home,
  type NewThing as Thing,
} from "./api.ts";
import { TakePicture } from "./Camera.tsx";
import { Picture } from "./Picture.tsx";

const KIND = { freezer: "a freezer", fridge: "a fridge", cupboard: "a cupboard" } as const;

export function NewThing({
  code,
  places,
  secret,
  onMade,
  onCamera,
}: {
  code: string;
  places: Home["places"];
  secret: string;
  onMade: (done: Done, said: string) => void;
  onCamera?: (taking: boolean) => void; // the scanner closes its camera while the label is photographed
}): JSX.Element {
  const [thing, setThing] = useState<Thing | null>(null);
  const [name, setName] = useState("");
  const [size, setSize] = useState("");
  const [perPack, setPerPack] = useState(1);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [taking, setTaking] = useState(false);

  const fill = useCallback((t: Thing) => {
    setThing(t);
    setName(t.name);
    setSize(t.size);
    setPerPack(t.perPack ?? 1);
  }, []);

  useEffect(() => {
    let live = true;
    lookUp(code, secret).then(
      (t) => live && fill(t),
      (error: unknown) => live && setNote(error instanceof Error ? error.message : String(error)),
    );
    return () => {
      live = false;
    };
  }, [code, secret, fill]);

  function take(on: boolean) {
    setTaking(on);
    onCamera?.(on);
  }

  async function read(photo: Blob) {
    take(false);
    setBusy(true);
    setNote("Reading the label on the PC…");
    try {
      fill(await readLabel(code, photo, secret));
      setNote("");
    } catch (error) {
      setNote(error instanceof Error ? error.message : String(error));
    }
    setBusy(false);
  }

  async function make(placeId: number, placeName: string) {
    setBusy(true);
    setNote("");
    try {
      const done = await makeNew(
        { code, name: name.trim(), size: size.trim(), perPack, placeId },
        secret,
      );
      localStorage.setItem(LAST_PLACE, String(placeId));
      onMade(done, `New, and added to ${placeName}`);
    } catch (error) {
      setNote(error instanceof Error ? error.message : String(error));
      setBusy(false);
    }
  }

  if (!thing)
    return (
      <section className="act new" aria-label="New thing">
        <p className="note">{note || `New barcode ${code}: looking it up…`}</p>
      </section>
    );

  const suggested = thing.placeId;
  const found =
    thing.sources.length === 0
      ? "Nobody knows this one yet: type its name."
      : `From ${thing.sources.join(" and ")}${thing.complete ? "" : ", which didn't know all of it"}. Change anything that's off.`;
  return (
    <section className="act new" aria-label="New thing">
      <div className="product">
        <span className="photo">
          <Picture path={thing.picture} secret={secret} />
        </span>
        <div className="fields">
          <p className="note">New: {code}</p>
          <label>
            Name
            <textarea
              value={name}
              rows={2}
              onChange={(e) => setName(e.target.value.replaceAll("\n", " "))}
              autoComplete="off"
            />
          </label>
          <label>
            Size
            <input
              value={size}
              placeholder="not found: type it, like 19 oz"
              onChange={(e) => setSize(e.target.value)}
              autoComplete="off"
            />
          </label>
        </div>
      </div>
      <p className="note">{found}</p>
      {!thing.complete && (
        <button type="button" className="retake" disabled={busy} onClick={() => take(true)}>
          📷 Read the label
        </button>
      )}
      {taking && <TakePicture onPhoto={(p) => void read(p)} onCancel={() => take(false)} />}
      <fieldset className="count">
        <legend>Pieces in a pack</legend>
        <button
          type="button"
          aria-label="One fewer"
          disabled={perPack <= 1}
          onClick={() => setPerPack(perPack - 1)}
        >
          −
        </button>
        <output aria-live="polite">{perPack}</output>
        <button type="button" aria-label="One more" onClick={() => setPerPack(perPack + 1)}>
          +
        </button>
        <span className="note">
          {perPack === 1
            ? "One thing: you'll say how much is left"
            : `Counted: adding a pack adds ${perPack}`}
        </span>
      </fieldset>
      <h3>
        Where does it go? <span className="note">Looks like {KIND[thing.kind]} thing</span>
      </h3>
      <div className="choices">
        {places
          .toSorted((a, b) => Number(b.id === suggested) - Number(a.id === suggested))
          .map((p) => (
            <button
              key={p.id}
              type="button"
              className={p.id === suggested ? "suggested" : ""}
              disabled={busy || name.trim() === ""}
              onClick={() => void make(p.id, p.name)}
            >
              {p.name}
            </button>
          ))}
      </div>
      <p role="alert" className="note">
        {note || (busy ? "Making it in Grocy…" : "")}
      </p>
    </section>
  );
}
