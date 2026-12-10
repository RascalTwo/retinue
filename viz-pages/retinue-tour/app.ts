import {
  arrowMarkers,
  connect,
  labelBox,
  loadHash,
  must,
  need,
  saveHash,
  side,
  esc,
  vizAudit,
  type Box,
} from "@viz/kit";
import { cards, edges, kinds, rules, zones, type Card, type Edge, type Kind } from "./data.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const REPO = "https://github.com/RascalTwo/retinue";

// ---- geometry: define each box once, derive the rest -----------------------------------------

const COL = 150;
const ROW = 126;
const NODE_W = 124;
const NODE_H = 74;
const X0 = 12;
const TOP = 8;
const VIEW_W = X0 * 2 + 6 * COL + NODE_W;
const STUB = 30;

interface Placed extends Box {
  card: Card;
}

const placed = new Map<string, Placed>();
for (const card of cards) {
  placed.set(card.id, {
    card,
    x: X0 + card.col * COL,
    y: TOP + card.row * ROW + 32,
    w: NODE_W,
    h: NODE_H,
  });
}
const at = (id: string): Placed => must(placed.get(id), `node ${id}`);
const cardOf = (id: string): Card => at(id).card;

const kindColor = (k: Kind): string => kinds[k].color;

/** A line takes the colour of the end that is a member, preferring where it starts. */
function edgeKind(e: Edge): Kind {
  const from = cardOf(e.from).kind;
  return from === "device" ? cardOf(e.to).kind : from;
}

function pathFor(e: Edge, reverse = false): string {
  const a = at(reverse ? e.to : e.from);
  const b = at(reverse ? e.from : e.to);
  if (e.arc) {
    const p = side(a, "bottom");
    const q = side(b, "bottom");
    return `M ${p.x} ${p.y} Q ${(p.x + q.x) / 2} ${p.y + 54} ${q.x} ${q.y}`;
  }
  return connect(a, b);
}

// ---- state --------------------------------------------------------------------------------

interface Saved {
  sel: string;
}

const saved = loadHash<Saved>();
let selected = typeof saved.sel === "string" && placed.has(saved.sel) ? saved.sel : "switchboard";

const isKind = (k: unknown): k is Kind => typeof k === "string" && k in kinds;
const kindIds = Object.keys(kinds).filter(isKind);

function persist(): void {
  saveHash({ sel: selected });
}

// ---- the map ------------------------------------------------------------------------------

const svg = need<SVGSVGElement>("#map-svg");
svg.setAttribute("viewBox", `0 0 ${VIEW_W} 790`); // the width the boxes are laid out to, so nothing at the right edge is cut
const defsEl = need<SVGDefsElement>("#defs");
const zonesEl = need<SVGGElement>("#zones");
const edgesEl = need<SVGGElement>("#edges");
const stubsEl = need<SVGGElement>("#stubs");
const nodesEl = need<SVGGElement>("#nodes");
const captionsEl = need<SVGGElement>("#captions");

function svgEl<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string>,
): SVGElementTagNameMap[K] {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

function drawZones(): void {
  for (const z of zones) {
    const y = TOP + z.rows[0] * ROW;
    const extra = z.id === "mac" ? 26 : 0;
    const h = (z.rows[1] - z.rows[0]) * ROW + ROW - 10 + extra;
    const g = svgEl("g", { "data-viz-id": `zone-${z.id}`, "data-label": z.title });
    g.append(
      svgEl("rect", {
        class: "zone",
        x: "2",
        y: String(y),
        width: String(VIEW_W - 4),
        height: String(h),
        rx: "10",
        fill: z.tint,
        "fill-opacity": "0.07",
      }),
    );
    const t = svgEl("text", { class: "zone-title", x: "14", y: String(y + 20) });
    t.textContent = z.title;
    const n = svgEl("tspan", { class: "zone-note", dx: "12" });
    n.textContent = z.note;
    t.append(n);
    captionsEl.append(t); // above the lines, so none strikes through a caption
    zonesEl.append(g);
  }
}

/** A long edge is drawn as two short stubs, one leaving the source and one entering the target; the full line appears only when it is lit. */
function drawStubs(e: Edge, k: Kind): void {
  const s = side(at(e.from), "top");
  const t = side(at(e.to), "bottom");
  const color = kindColor(k);
  const stub = (d: string, id: string, label: string): SVGPathElement =>
    svgEl("path", {
      d,
      fill: "none",
      stroke: color,
      "stroke-width": "2",
      "marker-end": `url(#ah-${k})`,
      "data-viz-id": id,
      "data-label": label,
    });
  stubsEl.append(
    stub(`M ${s.x} ${s.y} L ${s.x} ${s.y - STUB}`, `stub-out-${e.id}`, `${e.label ?? ""} (leaves)`),
    stub(`M ${t.x} ${t.y + STUB} L ${t.x} ${t.y}`, `stub-in-${e.id}`, `${e.dest ?? ""} (arrives)`),
  );
  const text = (x: number, y: number, label: string): SVGTextElement => {
    const el = svgEl("text", { class: "edge-label", x: String(x), y: String(y) });
    el.textContent = label;
    return el;
  };
  stubsEl.append(
    text(s.x + 8, s.y - STUB / 2 + 4, e.label ?? ""),
    text(t.x + 8, t.y + STUB / 2 + 4, e.dest ?? ""),
  );
}

function drawEdges(): void {
  const palette: Record<string, string> = { "ah-dim": "#7d8aa3" };
  for (const k of kindIds) palette[`ah-${k}`] = kindColor(k);
  defsEl.innerHTML = arrowMarkers(palette).replaceAll(/^<defs>|<\/defs>$/gu, "");
  for (const e of edges) {
    const k = edgeKind(e);
    const path = svgEl("path", {
      class: `edge ${e.link}`,
      d: pathFor(e),
      stroke: kindColor(k),
      "marker-end": `url(#ah-${k})`,
      "data-viz-id": `edge-${e.id}`,
      "data-label": `${cardOf(e.from).name} to ${cardOf(e.to).name}`,
      "data-edge": e.id,
    });
    edgesEl.append(path);
    if (e.far === true) {
      drawStubs(e, k);
      continue;
    }
    if (e.label) {
      const src = at(e.from);
      const dst = at(e.to);
      const vertical = src.x === dst.x;
      const flat = src.y === dst.y;
      // Between rows the midpoint is the row border, beside the next row's caption: sit just under the
      // upper box, left of a straight line and right of a slanted one, so two lines from one box keep apart.
      const [x1, y1, x2, y2] = [
        src.x + NODE_W / 2,
        src.y + NODE_H / 2,
        dst.x + NODE_W / 2,
        dst.y + NODE_H / 2,
      ];
      const cy = flat ? y1 : Math.min(src.y, dst.y) + NODE_H + 12;
      const cx = flat ? (x1 + x2) / 2 : x1 + ((cy - y1) / (y2 - y1)) * (x2 - x1);
      const t = svgEl("text", {
        class: "edge-label",
        x: String(flat ? cx : vertical ? cx - 7 : cx + 7),
        y: String(flat ? cy - 7 : cy + 4),
        "text-anchor": flat ? "middle" : vertical ? "end" : "start",
        "data-edge-label": e.id,
      });
      t.textContent = e.label;
      edgesEl.append(t);
    }
  }
}

function drawNodes(): void {
  for (const [id, p] of placed) {
    const c = p.card;
    const g = svgEl("g", {
      class: "node",
      "data-viz-id": `node-${id}`,
      "data-label": c.name,
      "data-node": id,
    });
    const long = c.name.length > 17;
    const cls = [
      "node-card",
      c.ghost ? "ghost" : "",
      c.both ? "both" : "",
      id === selected ? "sel" : "",
    ];
    const html = `<button type="button" class="node-button" data-pick="${id}" aria-label="${esc(c.name)}: ${esc(c.tag)}">
      <div class="${cls.join(" ")}" style="--k:${kindColor(c.kind)}">
        <div class="node-name${long ? " long" : ""}">${esc(c.name)}</div>
        <div class="node-tag">${esc(c.tag)}</div>
      </div></button>`;
    g.insertAdjacentHTML("beforeend", labelBox(p, html));
    nodesEl.append(g);
  }
  nodesEl.addEventListener("click", (ev) => {
    const target = ev.target;
    if (!(target instanceof Element)) return;
    const id = target.closest<HTMLElement>("[data-pick]")?.dataset["pick"];
    if (id !== undefined) pick(id);
  });
}

/** The selected member's lines stand out; everything else stays quiet. */
function lit(): Set<string> {
  const es = new Set<string>();
  for (const e of edges) if (e.from === selected || e.to === selected) es.add(e.id);
  return es;
}

const farEdges = new Set(edges.filter((e) => e.far === true).map((e) => e.id));

function paintMap(): void {
  const on = lit();
  nodesEl.querySelectorAll<SVGGElement>("[data-node]").forEach((g) => {
    g.querySelector(".node-card")?.classList.toggle("sel", g.dataset["node"] === selected);
  });
  edgesEl.querySelectorAll<SVGElement>("[data-edge]").forEach((p) => {
    const id = p.dataset["edge"] ?? "";
    const bright = on.has(id);
    p.style.opacity = bright ? "1" : farEdges.has(id) ? "0" : "0.55";
    p.style.strokeWidth = bright ? "3.5" : "";
  });
}

// ---- the side panel -----------------------------------------------------------------------

const detailEl = need("#detail");

function neighbours(id: string): { out: Edge[]; into: Edge[] } {
  return { out: edges.filter((e) => e.from === id), into: edges.filter((e) => e.to === id) };
}

function renderDetail(): void {
  const c = cardOf(selected);
  const k = kinds[c.kind];
  const { out, into } = neighbours(selected);
  const near = (id: string, arrow: string): string =>
    `<button type="button" data-pick="${id}">${arrow} ${esc(cardOf(id).name)}</button>`;
  const link = c.folder
    ? `<a href="${REPO}/tree/main/members/${c.folder}" target="_blank" rel="noopener">Read ${esc(c.folder)}'s README ↗</a>`
    : "";
  const whoLabel = c.ghost ? "Not a member" : "A member";
  detailEl.innerHTML = `
    <span class="kind-chip" style="--k:${k.color}">${esc(k.label)}</span>
    <h3>${esc(c.name)}</h3>
    <div class="where">${whoLabel} · ${esc(c.where)}${c.both ? " · same code on both" : ""}</div>
    <div class="facet" style="--k:${k.color}"><h4>What it does</h4><p>${esc(c.what)}</p></div>
    <div class="facet" style="--k:${k.color}"><h4>Why it is built this way</h4><p>${esc(c.why)}</p></div>
    <div class="facet" style="--k:${k.color}"><h4>The clever bit</h4><p>${esc(c.clever)}</p></div>
    <div class="links">
      ${[...into.map((e) => near(e.from, "←")), ...out.map((e) => near(e.to, "→"))].join("")}
      ${link}
    </div>`;
}

function pick(id: string): void {
  if (!placed.has(id)) return;
  selected = id;
  persist();
  renderDetail();
  paintMap();
}

// ---- the rules ----------------------------------------------------------------------------

need("#rulesGrid").innerHTML = rules
  .map(
    (r, i) =>
      `<div class="rule" style="--c:${r.color}" data-viz-id="rule-${i + 1}" data-label="${esc(r.title)}"><h3>${esc(r.title)}</h3><p>${esc(r.text)}</p></div>`,
  )
  .join("");

// ---- chapter nav --------------------------------------------------------------------------

const navLinks = [...document.querySelectorAll<HTMLAnchorElement>(".chapter-nav a[href^='#']")];
function markNav(): void {
  let current = navLinks[0]?.getAttribute("href") ?? "";
  for (const a of navLinks) {
    const href = a.getAttribute("href") ?? "";
    const el = document.querySelector(href);
    if (el && el.getBoundingClientRect().top < 140) current = href;
  }
  for (const a of navLinks) a.classList.toggle("on", a.getAttribute("href") === current);
}
addEventListener("scroll", markNav, { passive: true });

// ---- go -----------------------------------------------------------------------------------

drawZones();
drawEdges();
drawNodes();
renderDetail();
paintMap();
markNav();
requestAnimationFrame(() => {
  vizAudit(svg);
});

// The detail panel's neighbour chips are buttons inside it, so one listener covers them.
detailEl.addEventListener("click", (ev) => {
  const t = ev.target;
  if (!(t instanceof Element)) return;
  const id = t.closest<HTMLElement>("[data-pick]")?.dataset["pick"];
  if (id !== undefined) pick(id);
});
