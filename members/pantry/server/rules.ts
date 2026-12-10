// Pantry's own rules over Grocy's numbers: how much is left in words, barcode forms, and what "¾ left" means to Grocy.

const QUARTERS = ["", "¼", "½", "¾"];

/** How much is left, as a person says it: pieces are counted, anything else is about how many packages. */
export function left(amount: number, counted: boolean): string {
  if (counted) return `${Math.round(amount)} left`;
  let whole = Math.floor(amount + 1e-9);
  let quarters = Math.round((amount - whole) * 4);
  if (quarters === 0 && amount - whole > 1e-9) quarters = 1; // a little is still some, not none
  if (quarters === 4) [whole, quarters] = [whole + 1, 0];
  if (quarters === 0) return whole === 1 ? "" : `×${whole}`;
  return `${whole || ""}${QUARTERS[quarters]} left`;
}

/** Grocy keeps amounts to 4 places; 1 - 0.75 must not go as 0.25000000000000006. */
export const round4 = (n: number): number => Math.round(n * 10_000) / 10_000;

/** UPC-E's 8 digits written out as the UPC-A they stand for (GS1's zero-suppression rules). */
function upcEToA(e: string): string | null {
  if (!/^[01]\d{7}$/u.test(e)) return null;
  const [s, d1, d2, d3, d4, d5, d6, check] = e.split("");
  const body =
    d6 === "0" || d6 === "1" || d6 === "2"
      ? `${d1}${d2}${d6}0000${d3}${d4}${d5}`
      : d6 === "3"
        ? `${d1}${d2}${d3}00000${d4}${d5}`
        : d6 === "4"
          ? `${d1}${d2}${d3}${d4}00000${d5}`
          : `${d1}${d2}${d3}${d4}${d5}0000${d6}`;
  return `${s}${body}${check}`;
}

/** A UPC-A squeezed to the UPC-E it can be printed as, when it has one (the reverse of upcEToA). */
function upcAToE(a: string): string | null {
  if (!/^[01]\d{11}$/u.test(a)) return null;
  const [s, m, item, check] = [a[0], a.slice(1, 6), a.slice(6, 11), a[11]];
  const e =
    /^\d\d[0-2]00$/u.test(m) && item.startsWith("00")
      ? `${m.slice(0, 2)}${item.slice(2)}${m[2]}`
      : m.endsWith("00") && item.startsWith("000")
        ? `${m.slice(0, 3)}${item.slice(3)}3`
        : m.endsWith("0") && item.startsWith("0000")
          ? `${m.slice(0, 4)}${item[4]}4`
          : item.startsWith("0000") && Number(item[4]) >= 5
            ? `${m}${item[4]}`
            : null;
  return e && upcEToA(`${s}${e}${check}`) === a ? `${s}${e}${check}` : null;
}

/**
 * Every form one barcode may be written in: the phone may read a UPC-A as EAN-13 (a leading 0) and Grocy may
 * hold either, or the 8-digit UPC-E. Two codes are the same product when their forms meet.
 */
export function barcodeForms(code: string): Set<string> {
  const forms = new Set([code]);
  const a =
    code.length === 13 && code.startsWith("0")
      ? code.slice(1)
      : code.length === 8
        ? upcEToA(code)
        : code;
  if (a?.length === 12) forms.add(a).add(`0${a}`);
  const e = a?.length === 12 ? upcAToE(a) : null;
  if (e) forms.add(e);
  return forms;
}

/** A stock entry as Grocy lists it, next to use first (opened first, then by due date, then oldest). */
export type Entry = { amount: number; open: number; stock_id: string; location_id: number };

/**
 * The package in hand at a place: the opened one if any, else the next sealed one (Grocy's own next-use order).
 * One package is one stock id, which Grocy may keep in several rows: opening part of a row splits it, and
 * undoing a use puts the amount back as a new row with the same stock id.
 */
function packageInHand(
  entries: Entry[],
): { stockId: string; amount: number; open: boolean } | null {
  const first = entries.find((e) => e.open) ?? entries[0];
  if (!first) return null;
  const rows = entries.filter((e) => e.stock_id === first.stock_id);
  return {
    stockId: first.stock_id,
    amount: rows.reduce((sum, e) => sum + e.amount, 0),
    open: rows.some((e) => e.open),
  };
}

/** How much of the package in hand is left, as a fraction of one package. */
export const inHand = (entries: Entry[]): number =>
  Math.min(packageInHand(entries)?.amount ?? 0, 1);

/**
 * What "now there's `target` left" asks of Grocy, for a package product at one place: use the difference from
 * the package in hand, then, if it was sealed and some stays, open what's left of it. In that order so Grocy can
 * undo it: undoing an open finds the rows it opened only while they hold what they held then. Both name the
 * package by its stock id. Null when the target isn't below what's in hand.
 */
export function usePlan(
  entries: Entry[],
  target: number,
): { stockId: string; consume: number; open: number } | null {
  const pack = packageInHand(entries);
  if (!pack || target < 0 || target >= inHand(entries)) return null;
  return {
    stockId: pack.stockId,
    consume: round4(inHand(entries) - target),
    open: !pack.open && target > 0 ? round4(target) : 0,
  };
}

/** Pieces in a pack, when a name or size says so ("6 ct", "4 pack", "12 x 355 ml"); null when it doesn't. */
export function piecesIn(text: string): number | null {
  const m =
    /\b(\d{1,3})\s*(?:ct|count|pk|pack|pcs|pieces|cups|bars|rolls|cans|bottles)\b/iu.exec(text) ??
    /\b(\d{1,3})\s*x\s*\d+(?:\.\d+)?\s*(?:fl\.?\s*oz|oz|g|kg|ml|cl|l|lbs?)\b/iu.exec(text); // "12 x 355 ml", not "20 x 20"
  const n = Number(m?.[1]);
  return n >= 2 ? n : null;
}

export type Kind = "freezer" | "fridge" | "cupboard";

/** Where a kind of thing is kept, from OFF category tags or a source's category text. Most things: a cupboard. */
export function kindOf(about: string[]): Kind {
  const text = about.join(" ").toLowerCase();
  if (/\bfrozen\b|en:frozen|ice-creams?\b|ice creams?\b|keep frozen/u.test(text)) return "freezer";
  if (
    /en:(?:dairies|milks|yogurts|cheeses|eggs|meats|fresh-[\w-]+|refrigerated-[\w-]+)(?:\s|$)|refrigerat|\b(?:dairy|milk|yogurt|cheese|eggs|deli|meat)\b(?! (?:crackers|snacks|flavou?red))/u.test(
      text,
    )
  )
    return "fridge";
  return "cupboard";
}

/** A Grocy place's kind: its freezer flag, else "fridge" in its name, else a cupboard. */
export const placeKind = (p: { name: string; is_freezer: number }): Kind =>
  p.is_freezer ? "freezer" : /fridge|refrigerator/iu.test(p.name) ? "fridge" : "cupboard";

/** Where a new thing of this kind goes: the place of that kind already holding the most things, else the first. */
export function suggestPlace(
  kind: Kind,
  places: { id: number; name: string; is_freezer: number }[],
  stock: { product_id: number; location_id: number; amount: number }[],
): number | null {
  const count = (id: number) =>
    new Set(stock.filter((s) => s.location_id === id && s.amount > 0).map((s) => s.product_id))
      .size;
  const fits = places.filter((p) => placeKind(p) === kind);
  return fits.toSorted((a, b) => count(b.id) - count(a.id))[0]?.id ?? null;
}

/** A name with its brand in front, as the names already in Grocy read ("Hostess Danish snack cakes"). */
export function withBrand(name: string, brand: string): string {
  const tame = (s: string) =>
    s === s.toUpperCase()
      ? s.toLowerCase().replaceAll(/(?<![\p{L}'])\p{L}/gu, (c) => c.toUpperCase())
      : s;
  const [n, b] = [tame(name.trim()), tame(brand.trim())];
  const letters = (s: string) => s.toLowerCase().replaceAll(/[^\p{L}\p{N}]/gu, "");
  if (!b || letters(n).includes(letters(b))) return n; // "Sun maid raisins" has "Sun-Maid"
  return `${b} ${n}`;
}
