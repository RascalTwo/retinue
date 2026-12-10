#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy"]
# ///
"""recall: search my data by meaning (EmbeddingGemma 2) and by keyword (FTS5, BM25) at once.

  recall put STORE [--window S] [--overlap S] [--unit U] [--model M] [--dedupe COS] < docs.jsonl  add or replace documents
  recall drop STORE [DOC ...]                  remove documents (no DOC: the whole store)
  recall search QUERY [--store S ...] [-n N] [--mode hybrid|vector|keyword] [--json]
                [--since D] [--until D] [--machine M] [--per-doc N]
  recall eval QUERIES.tsv --store S            hit@1/5/10 per mode; a line is `query<TAB>doc substring`
  recall docs STORE                            {doc: meta} as JSON: what a caller syncs against
  recall stores
  recall pull [PEER ...]                       refresh the read-only copy of each peer's part over ssh
  recall export [--after SEQ] [--epoch E]      this machine's changes after SEQ, as JSONL (what pull reads)
  recall adopt OLD.sqlite STORE                copy a store from an old database into this machine's part

A document line is {"doc": id, "title"?: str, "meta"?: {...}} plus ONE of
  "segments": [{"start", "end", "text"}, ...]   timed text, e.g. a transcript: recall chunks it
  "turns":    [{"role", "text", "at"?}, ...]    a conversation: recall chunks it by --unit
  "chunks":   [{"text", "meta"?}, ...]          already chunked by the caller
  "chunks":   [{"image": path, "text"?, "meta"?}]  images (a frame); text is its keyword text (OCR)

A store keeps the model of its first put (`put --model`, else MODEL); search embeds the query
once per model and fuses the rankings, since vectors from different models don't compare.

Chunking lives here, not in callers, because it is what we are still tuning: a new strategy
is a re-put, not a change in every caller.

The database is a cache, never a source: deletable, rebuilt by putting the documents again. A
vector is stored under a hash of (model, embedded text), so re-putting an unchanged document
embeds nothing.

Keyword search reads `"a phrase"`, AND / OR / NOT (capitals) and prefix* as FTS5 syntax; any other
query is the OR of its words. --since/--until (2026-10-01, or 7d / 2w / 12h ago, UTC) cut on a doc's
meta.started (else meta.recorded); --machine (mac, pc or a hostname) names a part. All three apply
before the top N. --per-doc N returns up to N chunks of a doc: best, latest, then the rest by score;
unset, it is 2 for the sessions store (a later chunk may overturn the best) and 1 for any other.

One part per machine, in ~/.cache/recall (RECALL_DIR overrides): recall-<machine>.sqlite holds
what this machine owns (its recordings, its chats) and is the only part put and drop write.
Every other recall-*.sqlite there is a peer's part, a read-only copy that `pull` refreshes from
the peer's change log (put and drop number each change), so nothing is indexed twice and
nothing is merged. Search reads every part as one; each hit names its part's `machine`.
"""

import argparse
import base64
import hashlib
import json
import os
import platform
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

# q8_0, not bf16 (which the 2026-10-11..13 evals ran on): the bf16 tags need MLX (Apple only),
# and a machine must embed its own queries. q8_0 runs on the Mac and on the PC's CUDA.
MODEL = os.environ.get("RECALL_MODEL", "embeddinggemma-2:270m-q8_0-text")
# q8_0 gives the same vectors on the Mac and on the PC's CUDA (cos 0.9999, 2026-10-16).
VISION_MODEL = "embeddinggemma-2:440m-q8_0-text-vision"  # images and text in one space


def _ollama(host):
    """OLLAMA_HOST as Ollama's own client reads it: scheme and port optional, and a bind-all
    address (the PC sets 0.0.0.0 so the server listens on Tailscale) means this machine."""
    u = urllib.parse.urlsplit(host if "://" in host else f"http://{host}")
    name = "127.0.0.1" if u.hostname in (None, "", "0.0.0.0", "::") else u.hostname
    return f"{u.scheme}://{name}:{u.port or 11434}"


OLLAMA = _ollama(os.environ.get("OLLAMA_HOST") or "127.0.0.1")
# From the model card (huggingface.co/google/embeddinggemma-2, Best Practices): "search
# result" for queries, a title slot for documents. Never invent a task string.
QUERY_PREFIX = "task: search result | query: "
DOC_PREFIX = "title: {title} | text: "
# Seconds of timed text per chunk. Sweep 2026-10-11 (91 queries, September, hybrid hit@1/5/10):
# 15s 60/86/89, 30s 58/85/88, 45s 55/87/87, 60s 60/84/88, 120s 54/79/88. 15-60 is flat within
# noise and 120 falls off; 45 sits mid-plateau at a third of 15s's vector count.
WINDOW = 45
# Seconds of neighbouring text each chunk also takes in, either side. Off: 432 fresh
# queries (2026-10-12, 140 September recordings, hybrid hit@1/5/10, MRR) gave none
# 354/413/425 .880, 5 s 357/420/428 .887, 10 s 355/414/427 .882, 20 s 358/412/427 .887;
# every pairwise MRR gap sits within about 2 points (p >= 0.43). 10 s's lead on the earlier
# 91 queries was noise, and overlap roughly doubled embedding time.
OVERLAP = 0
# A conversation's chunk: one turn (message), a prompt with its replies (exchange), or a
# fixed run of words across turns (window); long pieces split at WORDS in all three. Exchange:
# 260 synthetic queries (2026-10-13, a month of sessions, 2,449 docs, hybrid hit@1/5/10, MRR)
# gave exchange 236/259/259 .949, message 234/257/259 .940, window 232/259/260 .939; every
# pairwise gap is within 1 point (p >= 0.28), a tie. Exchange leads nominally in all three
# modes at 20k chunks; message needs 45k (2.3x the embedding), window 18k.
UNIT = "exchange"
WORDS = 300
BATCH = 64
OCR_BATCH = 40  # images per OCR call
RRF_K = 60  # reciprocal rank fusion's usual constant
DEPTH = 200  # chunks each ranker contributes to the fusion
MACHINE = os.environ.get("RECALL_MACHINE") or platform.node().split(".")[0].lower()  # as steno names it
CONFIG = Path(os.environ.get("RECALL_CONFIG") or Path.home() / ".config/recall/config.json")
_cfg = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
MACHINES = _cfg.get("aliases", {})  # --machine's short names: {"mac": "<hostname>", "pc": "<hostname>"}
PER_DOC = {"sessions": 2}  # chunks a doc returns when --per-doc is unset; other stores: 1
# Where each machine's part comes from: ssh host and how its shell runs recall, from RECALL_PEERS (JSON)
# or CONFIG's "peers" (see config.example.json). Empty: this machine is on its own.
PEERS = json.loads(os.environ["RECALL_PEERS"]) if os.environ.get("RECALL_PEERS") else _cfg.get("peers", {})

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (store TEXT NOT NULL, doc TEXT NOT NULL, title TEXT,
    meta TEXT, PRIMARY KEY (store, doc));
CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, store TEXT NOT NULL,
    doc TEXT NOT NULL, hash TEXT NOT NULL, meta TEXT);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(store, doc);
CREATE INDEX IF NOT EXISTS chunks_hash ON chunks(hash);
CREATE TABLE IF NOT EXISTS vecs (hash TEXT PRIMARY KEY, v BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS models (store TEXT PRIMARY KEY, model TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS changes (store TEXT NOT NULL, doc TEXT NOT NULL, seq INTEGER NOT NULL,
    gone INTEGER NOT NULL, PRIMARY KEY (store, doc));
CREATE INDEX IF NOT EXISTS changes_seq ON changes(seq);
CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def home():
    return Path(os.environ.get("RECALL_DIR") or Path.home() / ".cache/recall")


def part(machine=None):
    return home() / f"recall-{machine or MACHINE}.sqlite"


def connect(path=None):
    """This machine's part (or the database at path), ready to write."""
    path = Path(path or part())
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=120, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    # A new database is a new epoch: a peer holding seqs from an older one starts over.
    db.execute("INSERT OR IGNORE INTO info VALUES ('epoch', ?)", (uuid.uuid4().hex,))
    return db


def parts():
    """[(machine, db)]: this machine's part, then each peer's copy, opened read-only."""
    out = [(MACHINE, connect())]
    for p in sorted(home().glob("recall-*.sqlite")):
        if p != part():
            out.append((p.stem.removeprefix("recall-"), sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=120)))
    return out


def info(db, key, default=None):
    row = db.execute("SELECT value FROM info WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def _changed(db, store, doc, gone, seq=None):
    """Log a put or drop for peers; a copy keeps its owner's seq."""
    if seq is None:
        seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM changes").fetchone()[0]
    db.execute("INSERT OR REPLACE INTO changes VALUES (?, ?, ?, ?)", (store, doc, seq, int(gone)))


@contextmanager
def trylock(path):
    """Yield True while holding an exclusive lock on path, False when another process has it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def embed(texts, model=MODEL):
    """Unit vectors for texts (or {"image": base64} items), through Ollama."""
    body = json.dumps({"model": model, "input": texts}).encode()
    req = urllib.request.Request(f"{OLLAMA}/api/embed", body, {"content-type": "application/json"})
    v = np.array(json.load(urllib.request.urlopen(req, timeout=600))["embeddings"], dtype=np.float32)
    # Ollama silently drops image input it doesn't understand (an `images` key, a text-only
    # model) and embeds nothing: every vector comes back the same.
    if len(v) > 1 and isinstance(texts[0], dict) and np.ptp(v, axis=0).max() == 0:
        sys.exit(f"recall: {model} gave identical vectors for {len(v)} different images")
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def model_of(db, store):
    row = db.execute("SELECT model FROM models WHERE store = ?", (store,)).fetchone()
    return row[0] if row else MODEL


def timed_chunks(segments, window=WINDOW, overlap=OVERLAP):
    """Consecutive segments joined until a chunk spans `window` seconds. With `overlap`, a
    chunk's text also takes in segments up to that many seconds either side of it; its
    start and end stay its own."""
    groups, a = [], 0
    for i, s in enumerate(segments):
        if s["end"] - segments[a]["start"] >= window:
            groups.append((a, i + 1))
            a = i + 1
    if a < len(segments):
        groups.append((a, len(segments)))
    out = []
    for a, b in groups:
        lo, hi = a, b
        while lo > 0 and segments[lo - 1]["end"] > segments[a]["start"] - overlap:
            lo -= 1
        while hi < len(segments) and segments[hi]["start"] < segments[b - 1]["end"] + overlap:
            hi += 1
        out.append({"text": " ".join(s["text"].strip() for s in segments[lo:hi]),
                    "meta": {"start": segments[a]["start"], "end": segments[b - 1]["end"]}})
    return out


def _pieces(words, meta):
    return [{"text": " ".join(words[i:i + WORDS]), "meta": meta} for i in range(0, len(words), WORDS)]


def turn_chunks(turns, unit=UNIT):
    """Chunks of a conversation. meta.turn is the first turn a chunk covers."""
    if unit == "window":
        words = [(w, i) for i, t in enumerate(turns) for w in t["text"].split()]
        return [{"text": " ".join(w for w, _ in words[i:i + WORDS]), "meta": {"turn": words[i][1]}}
                for i in range(0, len(words), WORDS)]
    groups = []
    for i, t in enumerate(turns):
        if unit == "message" or not groups or t["role"] == "user":
            groups.append((i, []))
        groups[-1][1].append(t["text"])
    return [c for i, texts in groups for c in _pieces(" ".join(texts).split(), {"turn": i})]


def _dedupe(db, chunks, hashes, vec, cos):
    for i in range(0, len(hashes), 500):
        part = [h for h in hashes[i:i + 500] if h not in vec]
        vec |= {h: np.frombuffer(v, dtype=np.float32) for h, v in db.execute(
            f"SELECT hash, v FROM vecs WHERE hash IN ({','.join('?' * len(part))})", part)}
    kept = []
    for c, h in zip(chunks, hashes):
        if kept and float(vec[h] @ vec[kept[-1][1]]) >= cos:
            if "end" in (c.get("meta") or {}):
                kept[-1][0]["meta"] = {**kept[-1][0]["meta"], "end": c["meta"]["end"]}
            continue
        kept.append((dict(c), h))
    return [c for c, _ in kept], [h for _, h in kept]


def put(db, store, doc, window=WINDOW, overlap=OVERLAP, unit=UNIT, model=None, dedupe=None, ocr=None):
    """Replace one document's chunks; embed only text (or images) the cache has never seen.
    dedupe: drop a chunk whose vector is at least this cosine to the last one kept; the kept
    one's meta.end stretches over it (one frame per thing on screen: D97 in steno-screen-search).
    ocr: a command that reads images (argv) and prints {path: text}; it runs on the kept chunks'
    "ocr" images only, after dedupe, and their text becomes the chunks' keyword text."""
    held = model_of(db, store)
    if model and model != held and db.execute("SELECT 1 FROM docs WHERE store = ?", (store,)).fetchone():
        sys.exit(f"recall: store {store} holds {held} vectors; drop it before putting {model}")
    model = model or held
    db.execute("INSERT OR REPLACE INTO models VALUES (?, ?)", (store, model))
    chunks = (doc["chunks"] if "chunks" in doc else turn_chunks(doc["turns"], unit) if "turns" in doc
              else timed_chunks(doc["segments"], window, overlap))
    chunks = [c for c in chunks if c.get("image") or c["text"].strip()]
    prefix = DOC_PREFIX.format(title=doc.get("title") or "none")
    texts = [{"image": base64.b64encode(Path(c["image"]).read_bytes()).decode()} if c.get("image")
             else prefix + c["text"] for c in chunks]
    hashes = [hashlib.sha256(f"{model}\n{t if isinstance(t, str) else t['image']}".encode()).hexdigest()
              for t in texts]
    have = set()
    for i in range(0, len(hashes), 500):
        part = hashes[i:i + 500]
        have |= {h for (h,) in db.execute(
            f"SELECT hash FROM vecs WHERE hash IN ({','.join('?' * len(part))})", part)}
    todo = list({h: t for h, t in zip(hashes, texts) if h not in have}.items())
    new = []
    for i in range(0, len(todo), BATCH):  # embedding holds no lock
        part = todo[i:i + BATCH]
        new += zip([h for h, _ in part], embed([t for _, t in part], model))
    if dedupe is not None:
        chunks, hashes = _dedupe(db, chunks, hashes, dict(new), dedupe)
    if ocr:
        chunks = _read_screens(chunks, ocr)
    db.execute("BEGIN IMMEDIATE")
    try:
        db.executemany("INSERT OR IGNORE INTO vecs VALUES (?, ?)", [(h, v.tobytes()) for h, v in new])
        _insert(db, store, doc["doc"], doc.get("title"), json.dumps(doc.get("meta") or {}),
                [(h, json.dumps(c.get("meta") or {}), c.get("text") or "") for c, h in zip(chunks, hashes)])
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return len(chunks), len(new)


def _read_screens(chunks, ocr):
    paths, text = [c["ocr"] for c in chunks if c.get("ocr")], {}
    for i in range(0, len(paths), OCR_BATCH):  # batches keep Windows' 32k command line in reach
        text |= json.loads(subprocess.run([*ocr, *paths[i:i + OCR_BATCH]], capture_output=True, text=True,
                                          check=True).stdout)
    return [{**c, "text": text.get(c["ocr"], "")} if c.get("ocr") else c for c in chunks]


def _insert(db, store, doc, title, meta, chunks, seq=None):
    """Replace a doc's rows with these chunks [(hash, meta json, text)]; inside a transaction."""
    _drop(db, store, doc)
    db.execute("INSERT INTO docs VALUES (?, ?, ?, ?)", (store, doc, title, meta))
    for h, m, text in chunks:
        cid = db.execute("INSERT INTO chunks (store, doc, hash, meta) VALUES (?, ?, ?, ?)",
                         (store, doc, h, m)).lastrowid
        db.execute("INSERT INTO fts (rowid, text) VALUES (?, ?)", (cid, text))
    _changed(db, store, doc, False, seq)


def _drop(db, store, doc):
    ids = [i for (i,) in db.execute("SELECT id FROM chunks WHERE store = ? AND doc = ?", (store, doc))]
    db.executemany("DELETE FROM fts WHERE rowid = ?", [(i,) for i in ids])
    db.execute("DELETE FROM chunks WHERE store = ? AND doc = ?", (store, doc))
    db.execute("DELETE FROM docs WHERE store = ? AND doc = ?", (store, doc))


def drop(db, store, docs=None):
    whole = not docs
    docs = docs or [d for (d,) in db.execute("SELECT doc FROM docs WHERE store = ?", (store,))]
    db.execute("BEGIN IMMEDIATE")
    for d in docs:
        _drop(db, store, d)
        _changed(db, store, d, True)
    if whole:
        db.execute("DELETE FROM models WHERE store = ?", (store,))
    db.execute("COMMIT")
    gc(db)


def gc(db):
    """Forget vectors no chunk points at any more."""
    db.execute("DELETE FROM vecs WHERE hash NOT IN (SELECT hash FROM chunks)")


def _in(stores, since=None, until=None):
    """(join, where, args) limiting chunk queries to stores and to docs dated within [since, until)."""
    join, where, args = "", "", []
    if stores:
        where, args = f" AND c.store IN ({','.join('?' * len(stores))})", list(stores)
    if since or until:
        join = " JOIN docs d ON d.store = c.store AND d.doc = c.doc"
        day = "COALESCE(json_extract(d.meta, '$.started'), json_extract(d.meta, '$.recorded'))"
        for bound, op in ((since, ">="), (until, "<")):
            if bound:
                where, args = f"{where} AND {day} {op} ?", [*args, bound]
    return join, where, args


def _when(text, until=False):
    """The UTC string a doc's date is compared with: `7d`, `2w`, `12h` ago, or a date (an --until
    date takes in its whole day, so it becomes the next one; the cut is exclusive)."""
    m = re.fullmatch(r"(\d+)([hdw])", text)
    if m:
        ago = timedelta(**{{"h": "hours", "d": "days", "w": "weeks"}[m[2]]: int(m[1])})
        return (datetime.now(timezone.utc) - ago).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return (date.fromisoformat(text) + timedelta(days=until)).isoformat()
    except ValueError:
        sys.exit(f"recall: can't read the date {text!r}: use 2026-10-01, or 7d, 2w, 12h ago")


def _vector(db, qv, stores, since=None, until=None):
    """[(score, chunk id)], the best DEPTH."""
    join, where, args = _in(stores, since, until)
    rows = db.execute(f"SELECT c.id, v.v FROM chunks c JOIN vecs v USING (hash){join} WHERE 1{where}", args).fetchall()
    if not rows:
        return []
    # ponytail: every vector read from SQLite per query; keep a .npy beside the db if this is slow
    mat = np.frombuffer(b"".join(v for _, v in rows), dtype=np.float32).reshape(len(rows), -1)
    scores = mat @ qv
    return [(float(scores[i]), rows[i][0]) for i in np.argsort(-scores)[:DEPTH]]


def _by_model(db, stores):
    """{model: its stores} for the stores searched (all stores when none are named)."""
    stores = stores or [s for (s,) in db.execute("SELECT DISTINCT store FROM chunks")]
    out = {}
    for s in stores:
        out.setdefault(model_of(db, s), []).append(s)
    return out


SYNTAX = re.compile(r'"[^"]+"|\b(?:AND|OR|NOT)\b|\w\*')
TERM = re.compile(r'"([^"]*)"|\b(AND|OR|NOT)\b|(\w+)(\*)?')


def _match(query):
    """The FTS5 MATCH string for a query, or None when it has no words. Plain text is the OR of its
    words. With a "phrase", a capital AND/OR/NOT or a word*, those apply, and terms with no operator
    between them are still OR'd. Built term by term, every term quoted, so no input is a syntax error."""
    if not SYNTAX.search(query):
        return " OR ".join(f'"{w}"' for w in re.findall(r"\w+", query)) or None
    out = []
    for phrase, op, word, star in TERM.findall(query):
        if op:
            if out and out[-1] in ("AND", "OR", "NOT"):  # the later of two in a row wins
                out.pop()
            if out:  # none leads
                out.append(op)
        elif word or re.search(r"\w", phrase):
            if out and out[-1] not in ("AND", "OR", "NOT"):
                out.append("OR")
            out.append(f'"{word or phrase}"{star}')
    while out and out[-1] in ("AND", "OR", "NOT"):  # none trails
        out.pop()
    return " ".join(out) or None


def _keyword(db, query, stores, since=None, until=None):
    match = _match(query)
    if not match:
        return []
    join, where, args = _in(stores, since, until)
    # BM25 (rank, lower is better) compares across parts closely enough: one corpus split in two.
    return [(-r, i) for (i, r) in db.execute(
        f"SELECT c.id, fts.rank FROM fts JOIN chunks c ON c.id = fts.rowid{join} WHERE fts MATCH ?{where}"
        f" ORDER BY fts.rank LIMIT {DEPTH}", [match, *args])]


def _merged(scored):
    """Each part's [(score, chunk id)] -> one ranking of (part, chunk id), the best DEPTH."""
    return [(p, cid) for _, p, cid in sorted(((s, p, c) for p, ranked in scored for s, c in ranked),
                                             key=lambda x: -x[0])[:DEPTH]]


def search(dbs, query, stores=(), n=10, mode="hybrid", since=None, until=None, machine=None, per_doc=None):
    """Best n documents for query across parts [(machine, db)] (or one db): each scores as its best
    chunk, rankers fused by RRF. A ranker is one model's vectors, or keywords, over every part.
    since, until and machine narrow the candidates before any ranker cuts to its best. A document
    returns up to per_doc chunks (unset: PER_DOC for its store): its best, its latest (a later chunk may
    overturn the best), the rest."""
    dbs = [(None, dbs)] if isinstance(dbs, sqlite3.Connection) else dbs
    if machine:
        machine = MACHINES.get(machine, machine)
        dbs = [(m, db) for m, db in dbs if m == machine]
        if not dbs:
            sys.exit(f"recall: no part for machine {machine}: have {', '.join(m for m, _ in parts())}")
    since, until = since and _when(since), until and _when(until, until=True)
    lists = []
    if mode != "keyword":
        by_model = {}
        for p, (_, db) in enumerate(dbs):
            for m, s in _by_model(db, stores).items():
                by_model.setdefault(m, []).append((p, s))
        for m, where in by_model.items():
            qv = embed([QUERY_PREFIX + query], m)[0]
            lists.append(_merged((p, _vector(dbs[p][1], qv, s, since, until)) for p, s in where))
    if mode != "vector":
        lists.append(_merged((p, _keyword(db, query, stores, since, until)) for p, (_, db) in enumerate(dbs)))
    score = {}
    for ranked in lists:
        for r, key in enumerate(ranked):
            score[key] = score.get(key, 0) + 1 / (RRF_K + r + 1)
    docs = {}  # (part, store, doc) -> [(chunk id, score, chunk meta)], best first
    for p, cid in sorted(score, key=score.get, reverse=True):
        store, doc, meta = dbs[p][1].execute("SELECT store, doc, meta FROM chunks WHERE id = ?", (cid,)).fetchone()
        docs.setdefault((p, store, doc), []).append((cid, score[p, cid], meta))
    hits = []
    for (p, store, doc), found in list(docs.items())[:n]:
        machine, db = dbs[p]
        title, meta = db.execute("SELECT title, meta FROM docs WHERE store = ? AND doc = ?", (store, doc)).fetchone()
        # chunk ids ascend through a document, so the highest is the latest
        for cid, sc, chunk in list(dict.fromkeys([found[0], max(found), *found]))[:per_doc or PER_DOC.get(store, 1)]:
            hits.append({"store": store, "doc": doc, "score": round(sc, 5), "chunk": json.loads(chunk),
                         "text": db.execute("SELECT text FROM fts WHERE rowid = ?", (cid,)).fetchone()[0],
                         "title": title, "meta": json.loads(meta), "machine": machine})
    return hits


def _doc_line(db, store, doc):
    """A doc with its chunks and vectors, as export writes it."""
    title, meta = db.execute("SELECT title, meta FROM docs WHERE store = ? AND doc = ?", (store, doc)).fetchone()
    rows = db.execute("SELECT c.hash, c.meta, f.text, v.v FROM chunks c JOIN fts f ON f.rowid = c.id "
                      "JOIN vecs v USING (hash) WHERE c.store = ? AND c.doc = ? ORDER BY c.id", (store, doc)).fetchall()
    return {"store": store, "doc": doc, "title": title, "meta": meta, "model": model_of(db, store),
            "chunks": [[h, m, t] for h, m, t, _ in rows], "vecs": {h: base64.b64encode(v).decode() for h, _, _, v in rows}}


def export(db, out, after=0, epoch=None):
    """This part's changes after seq `after`, oldest first, as JSONL; from 0 if epoch isn't ours."""
    mine = info(db, "epoch")
    after = after if epoch == mine else 0
    out.write(json.dumps({"machine": MACHINE, "epoch": mine, "after": after}) + "\n")
    db.execute("BEGIN")  # one snapshot: a put meanwhile waits for the next pull, never tears a doc
    try:
        for store, doc, seq, gone in db.execute("SELECT store, doc, seq, gone FROM changes WHERE seq > ? "
                                                "ORDER BY seq", (after,)).fetchall():
            line = {"store": store, "doc": doc, "gone": True} if gone else _doc_line(db, store, doc)
            out.write(json.dumps({**line, "seq": seq}) + "\n")
    finally:
        db.execute("COMMIT")
    out.flush()


def _apply(db, line, seq=None):
    """One exported doc into db; inside a transaction."""
    if line.get("gone"):
        _drop(db, line["store"], line["doc"])
        _changed(db, line["store"], line["doc"], True, seq)
        return
    db.execute("INSERT OR REPLACE INTO models VALUES (?, ?)", (line["store"], line["model"]))
    db.executemany("INSERT OR IGNORE INTO vecs VALUES (?, ?)",
                   [(h, base64.b64decode(v)) for h, v in line["vecs"].items()])
    _insert(db, line["store"], line["doc"], line["title"], line["meta"], line["chunks"], seq)


def receive(db, lines):
    """Apply a peer's export to its copy here; starts the copy over when the peer's part is new.
    Commits every 100 docs with the seq reached, so an interrupted pull resumes there."""
    head = json.loads(next(lines))
    db.execute("BEGIN IMMEDIATE")
    if head["epoch"] != info(db, "epoch") or head["after"] == 0:
        for table in ("docs", "chunks", "vecs", "models", "fts", "changes"):
            db.execute(f"DELETE FROM {table}")
        db.execute("DELETE FROM info WHERE key = 'seq'")
    db.execute("INSERT OR REPLACE INTO info VALUES ('epoch', ?)", (head["epoch"],))
    n = 0
    for raw in lines:
        if not raw.strip():
            continue
        line = json.loads(raw)
        _apply(db, line, line["seq"])
        db.execute("INSERT OR REPLACE INTO info VALUES ('seq', ?)", (str(line["seq"]),))
        n += 1
        if n % 100 == 0:
            db.execute("COMMIT")
            db.execute("BEGIN IMMEDIATE")
    db.execute("COMMIT")
    gc(db)
    return n


def pull(peer):
    """Refresh this machine's copy of peer's part over ssh. False when the peer is unreachable;
    the copy stays as it was (or as far as it got), searchable."""
    if peer not in PEERS:
        sys.exit(f"recall: no peer {peer!r}: set \"peers\" in {CONFIG} (see config.example.json) or RECALL_PEERS")
    db = connect(part(peer))
    cmd = f'{PEERS[peer]["recall"]} export --after {info(db, "seq", "0")} --epoch {info(db, "epoch")}'
    ssh = subprocess.Popen(["ssh", "-o", "ConnectTimeout=10", "-o", "BatchMode=yes", PEERS[peer]["ssh"], cmd],
                           stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        n = receive(db, iter(ssh.stdout)) if ssh.stdout else 0
    except StopIteration:  # no header: ssh or the peer's recall failed before writing anything
        n = None
    ok = ssh.wait() == 0 and n is not None
    print(f"recall pull {peer}: {n or 0} changes{'' if ok else ', failed (kept the copy)'}", file=sys.stderr)
    return ok


def adopt(db, old, store):
    """Copy a store from an older database (no change log) into this part, embedding nothing."""
    src = sqlite3.connect(f"file:{old}?mode=ro", uri=True)
    docs = [d for (d,) in src.execute("SELECT doc FROM docs WHERE store = ?", (store,))]
    db.execute("BEGIN IMMEDIATE")
    for d in docs:
        _apply(db, _doc_line(src, store, d))
    db.execute("COMMIT")
    return len(docs)


def log(query, stores, mode, hits):
    """Every search, kept: the (query, result) pairs a fine-tune would one day need."""
    d = Path(os.environ.get("RECALL_STATE") or Path.home() / ".local/state/recall")
    d.mkdir(parents=True, exist_ok=True)
    with (d / "searches.jsonl").open("a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "query": query, "stores": stores,
                            "mode": mode, "hits": [f"{h['store']}/{h['doc']}" for h in hits]}) + "\n")


def evaluate(dbs, path, stores):
    qs = [line.split("\t") for line in Path(path).read_text().splitlines() if "\t" in line]
    print(f"{len(qs)} queries\n{'mode':8} hit@1 hit@5 hit@10  ranks")
    for mode in ("hybrid", "vector", "keyword"):
        ranks = []
        for q, want in qs:
            hits = search(dbs, q, stores, n=1000, mode=mode)
            ranks.append(next((i + 1 for i, h in enumerate(hits) if want.strip() in h["doc"]), None))
        hit = lambda k: sum(1 for r in ranks if r and r <= k)  # noqa: E731
        print(f"{mode:8} {hit(1):5} {hit(5):5} {hit(10):6}  {ranks}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="recall", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("put")
    a.add_argument("store")
    a.add_argument("--window", type=float, default=WINDOW)
    a.add_argument("--overlap", type=float, default=OVERLAP)
    a.add_argument("--unit", choices=("message", "exchange", "window"), default=UNIT)
    a.add_argument("--model", help=f"the store's embedding model (first put only), e.g. {VISION_MODEL}")
    a.add_argument("--dedupe", type=float, metavar="COS", help="drop a chunk this similar to the last kept one")
    a.add_argument("--ocr", type=json.loads, metavar="JSON", help='command reading kept "ocr" images: ["exe", "arg"]')
    a = sub.add_parser("drop")
    a.add_argument("store")
    a.add_argument("docs", nargs="*")
    a = sub.add_parser("search")
    a.add_argument("query")
    a.add_argument("--store", action="append", default=[])
    a.add_argument("-n", type=int, default=10)
    a.add_argument("--mode", choices=("hybrid", "vector", "keyword"), default="hybrid")
    a.add_argument("--json", action="store_true")
    a.add_argument("--since", metavar="D", help="docs dated on or after D: 2026-10-01, or 7d / 2w / 12h ago (UTC)")
    a.add_argument("--until", metavar="D", help="docs dated on or before D (a date's whole day), or before 7d ago")
    a.add_argument("--machine", metavar="M", help="only a machine's docs: mac, pc, or a hostname")
    a.add_argument("--per-doc", type=int, metavar="N", help="up to N chunks per doc: best, latest, rest (sessions 2, else 1)")
    a = sub.add_parser("eval")
    a.add_argument("queries")
    a.add_argument("--store", action="append", default=[])
    a = sub.add_parser("docs")
    a.add_argument("store")
    sub.add_parser("stores")
    a = sub.add_parser("pull")
    a.add_argument("peers", nargs="*")
    a = sub.add_parser("export")
    a.add_argument("--after", type=int, default=0)
    a.add_argument("--epoch")
    a = sub.add_parser("adopt")
    a.add_argument("old")
    a.add_argument("store")
    args = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows' console codepage can't print OCR text
    db = connect()
    if args.cmd == "put":
        t, docs, chunks, new = time.time(), 0, 0, 0
        for line in sys.stdin:
            if line.strip():
                c, e = put(db, args.store, json.loads(line), args.window, args.overlap, args.unit, args.model,
                           args.dedupe, args.ocr)
                docs, chunks, new = docs + 1, chunks + c, new + e
        gc(db)
        print(f"{args.store}: {docs} docs, {chunks} chunks, {new} embedded in {time.time() - t:.0f}s",
              file=sys.stderr)
    elif args.cmd == "drop":
        drop(db, args.store, args.docs)
    elif args.cmd == "search":
        hits = search(parts(), args.query, args.store, args.n, args.mode, args.since, args.until, args.machine,
                      args.per_doc)
        log(args.query, args.store, args.mode, hits)
        if args.json:
            print(json.dumps(hits, indent=1))
        for h in [] if args.json else hits:
            at = f" @{h['chunk']['start']:.0f}s" if "start" in h["chunk"] else f" turn {h['chunk']['turn']}" if "turn" in h["chunk"] else ""
            print(f"{h['score']:.4f}  {h['machine']}:{h['store']}/{h['doc']}{at}\n        {h['text'][:160]}")
    elif args.cmd == "docs":
        print(json.dumps({d: json.loads(m) for d, m in
                          db.execute("SELECT doc, meta FROM docs WHERE store = ?", (args.store,))}))
    elif args.cmd == "eval":
        evaluate(parts(), args.queries, args.store)
    elif args.cmd == "export":
        export(db, sys.stdout, args.after, args.epoch)
    elif args.cmd == "pull":
        if not PEERS:
            sys.exit(f"recall pull: no peers: set \"peers\" in {CONFIG} (see config.example.json) or RECALL_PEERS")
        with trylock(home() / "pull.lock") as held:
            if not held:
                sys.exit("recall pull: already running")
            failed = [peer for peer in args.peers or [m for m in PEERS if m != MACHINE] if not pull(peer)]
        sys.exit(1 if failed else 0)
    elif args.cmd == "adopt":
        print(f"{args.store}: adopted {adopt(db, args.old, args.store)} docs", file=sys.stderr)
    else:
        for machine, part_db in parts():
            for store, docs, chunks in part_db.execute(
                    "SELECT store, COUNT(DISTINCT doc), COUNT(*) FROM chunks GROUP BY store"):
                print(f"{machine}\t{store}\t{docs} docs\t{chunks} chunks")


if __name__ == "__main__":
    main()
