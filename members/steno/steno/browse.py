"""Browsing the whole catalog: every machine's records listed and filtered, full-text
search over their segments, and one record's transcript with speaker provenance.

Listing and search go through a derived SQLite index (stdlib sqlite3, FTS5), because at
real scale nothing simpler is fast enough. Measured 2026-09-25 on ~/steno-data: 7,290
records, 1.9 GB of JSON, 5.8 M segments. Parsing every record takes 19 s and `grep -rli`
over records/ 24 s, so a scan per request is out; the index answers in milliseconds.

The index is a cache, never a source: one file per data repo under ~/.cache/steno/index
(STENO_INDEX_DIR overrides), outside both git repos, deletable at any time. Every call
first refreshes it by stat: a record whose (mtime, size) changed is re-read, a vanished
one dropped. So the first call after a fresh clone reads everything once; later calls
cost a directory walk (~130 ms at real scale).
"""

import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import labels
from .clips import find_record, private_dir
from .formats import probable, speaker_of
from .paths import REPO, _unquote, media_for_record, records_dir, relpath_of

# Bump when the tables change: a new file is built, the old one is left to be deleted.
SCHEMA_VERSION = 3
# A segment's FTS rowid is (record id << SHIFT) + its index, so a record's segments are
# one rowid range: deleting or searching one record never scans the whole table.
SHIFT = 20
STATUSES = ("transcribed", "absent", "has-speakers")

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY, rel TEXT UNIQUE NOT NULL, machine TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, recorded TEXT, media TEXT,
    language TEXT, duration REAL, segments INTEGER, chars INTEGER, speakers INTEGER,
    capture TEXT);
CREATE INDEX IF NOT EXISTS records_recorded ON records(recorded);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS segs USING fts5(
    text, start UNINDEXED, end UNINDEXED, tokenize='unicode61 remove_diacritics 2');
"""

# OBS names recordings "2026-09-01 09-00-00.mkv"; older trees file them as
# ".../20220331/08/16.mp4". The last date in the path wins.
_STAMP = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ _T](\d{2})-(\d{2})-(\d{2})")
_DAY = re.compile(r"((?:19|20)\d{2})-?([01]\d)-?([0-3]\d)(?!\d)")


def recorded_at(rel):
    """When a recording was made, from its path: "YYYY-MM-DDTHH:MM:SS", "YYYY-MM-DD",
    or None. The path is all both machines share: media mtimes exist only where the
    media is, and a record's own mtime is when git checked it out."""
    stamps = _STAMP.findall(rel)
    if stamps:
        y, mo, d, h, mi, s = stamps[-1]
        return f"{y}-{mo}-{d}T{h}:{mi}:{s}"
    days = _DAY.findall(rel)
    return "-".join(days[-1]) if days else None


BATCH = 200    # records per write transaction: the lock is let go between batches


def _db(repo):
    root = private_dir(Path(os.environ.get("STENO_INDEX_DIR")
                            or Path.home() / ".cache" / "steno" / "index"))
    key = hashlib.sha256(str(records_dir(repo).resolve()).encode()).hexdigest()[:16]
    db = sqlite3.connect(root / f"{key}.v{SCHEMA_VERSION}.sqlite", timeout=120,
                         isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    # WAL: readers never wait for a refresh writing, nor it for them.
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    _refresh(repo, db)
    return db


def _walk(repo):
    """rel -> (mtime_ns, size, path) for every record on disk now."""
    seen = {}
    root = records_dir(repo)
    for path in root.rglob("*.json") if root.is_dir() else []:
        try:
            st = path.stat()
        except FileNotFoundError:
            continue          # deleted (or a dangling link) since the listing
        seen[relpath_of(repo, path)] = (st.st_mtime_ns, st.st_size, path)
    return seen


def _overlays(repo):
    """The human-decision overlays' (name, mtime_ns, size), as the index last saw them."""
    d = labels.path(repo).parent
    return json.dumps(sorted((f.name, f.stat().st_mtime_ns, f.stat().st_size)
                             for f in d.glob("*.json")) if d.is_dir() else [])


def _refresh(repo, db):
    """Bring the index level with records/ on disk. The walk and the diff take no lock,
    so an unchanged catalog costs no write at all; changes are written BATCH records to a
    transaction, so a cold build never holds the lock for minutes.

    `speakers` counts overlay decisions (labels.py) too, so when any overlay changes, every
    record an overlay names now or named before is re-read."""
    seen = _walk(repo)
    known = {r["rel"]: (r["mtime_ns"], r["size"])
             for r in db.execute("SELECT rel, mtime_ns, size FROM records")}
    changed = {rel for rel in known.keys() | seen.keys()
               if known.get(rel) != seen.get(rel, (None, None, None))[:2]}
    overlay, sig = labels.load(repo), _overlays(repo)
    was = db.execute("SELECT value FROM meta WHERE key = 'overlays'").fetchone()
    was = json.loads(was["value"]) if was else {"sig": "", "rels": []}
    if was["sig"] != sig:
        changed |= (set(overlay["records"]) | set(was["rels"])) & seen.keys()
    changed = sorted(changed)
    for i in range(0, len(changed), BATCH):
        batch = changed[i:i + BATCH]
        parsed = {rel: _read(seen[rel][2]) for rel in batch if rel in seen}
        db.execute("BEGIN IMMEDIATE")
        try:
            for rel in batch:
                # By rel, inside the lock: two refreshers racing both land one row.
                _drop(db, rel)
                if parsed.get(rel) is not None:
                    mtime, size, _ = seen[rel]
                    _add(db, rel, mtime, size, labels.join(parsed[rel], rel, overlay))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    if was["sig"] != sig:
        db.execute("INSERT OR REPLACE INTO meta VALUES ('overlays', ?)",
                   (json.dumps({"sig": sig, "rels": sorted(overlay["records"])}),))


def _drop(db, rel):
    row = db.execute("SELECT id FROM records WHERE rel = ?", (rel,)).fetchone()
    if row is not None:
        db.execute("DELETE FROM records WHERE id = ?", (row["id"],))
        db.execute("DELETE FROM segs WHERE rowid BETWEEN ? AND ?",
                   (row["id"] << SHIFT, ((row["id"] + 1) << SHIFT) - 1))


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"unreadable: {path}", file=sys.stderr)
        return None


def _add(db, rel, mtime, size, data):
    segments = (data.get("segments") or [])[: 1 << SHIFT]
    named = any((speaker_of(s) or {}).get("name") for s in segments)
    rid = db.execute(
        "INSERT INTO records (rel, machine, mtime_ns, size, recorded, media, language,"
        " duration, segments, chars, speakers, capture) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (rel, rel.split("/")[0], mtime, size, recorded_at(rel), data.get("media"),
         data.get("language"), segments[-1]["end"] if segments else None, len(segments),
         len(data.get("text", "")), named,
         json.dumps(data["capture"]) if data.get("capture") else None)).lastrowid
    assert rid is not None
    db.executemany("INSERT INTO segs (rowid, text, start, end) VALUES (?,?,?,?)",
                   [((rid << SHIFT) + i, s.get("text", ""), s["start"], s["end"])
                    for i, s in enumerate(segments)])


def _row(repo, r):
    """An index row as the list and search return it."""
    rel, machine = r["rel"], r["machine"]
    return {"record": rel, "machine": machine,
            "name": _unquote(rel.rsplit("/", 1)[-1])[: -len(".json")],
            "media_path": str(media_for_record(repo, records_dir(repo) / rel, machine)),
            "recorded": r["recorded"], "media": r["media"], "language": r["language"],
            "duration": r["duration"], "segments": r["segments"], "chars": r["chars"],
            "speakers": bool(r["speakers"]),
            "capture": json.loads(r["capture"]) if r["capture"] else None}


def _filters(machine, since, until, status):
    where, args = [], []
    if machine:
        where.append("machine = ?")
        args.append(machine)
    if since:
        where.append("substr(recorded, 1, 10) >= ?")
        args.append(since)
    if until:
        where.append("substr(recorded, 1, 10) <= ?")
        args.append(until)
    if status is not None:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        where.append({"transcribed": "media IS NOT 'absent'", "absent": "media = 'absent'",
                      "has-speakers": "speakers"}[status])
    return (" AND ".join(where) or "1"), args


ORDER = "ORDER BY recorded IS NULL, recorded DESC, rel"


def recordings(repo=REPO, machine=None, since=None, until=None, status=None,
               limit=50, offset=0):
    """Every machine's records, newest recording first, filtered and paged.

    `since`/`until` are inclusive YYYY-MM-DD days of the recording (recorded_at: a
    record whose path carries no date matches no date filter). `status` is
    transcribed (media still present), absent (media gone), or has-speakers.
    Returns {total, offset, machines, records: [...]}; `machines` ignores filters.
    """
    where, args = _filters(machine, since, until, status)
    with closing(_db(repo)) as db:
        total = db.execute(f"SELECT count(*) FROM records WHERE {where}", args).fetchone()[0]
        rows = db.execute(f"SELECT * FROM records WHERE {where} {ORDER} LIMIT ? OFFSET ?",
                          [*args, limit, offset]).fetchall()
        machines = [m for (m,) in db.execute("SELECT DISTINCT machine FROM records ORDER BY 1")]
    return {"total": total, "offset": offset, "machines": machines,
            "records": [_row(repo, r) for r in rows]}


def query_terms(query):
    return re.findall(r"\w+", query)


def marks(text, terms):
    """[start, end) spans of `text` that the query matched: each term as a word prefix,
    case-insensitively, as the FTS query matches it. Overlaps merged."""
    spans = sorted(m.span() for t in terms
                   for m in re.finditer(rf"\b{re.escape(t)}\w*", text, re.IGNORECASE))
    out = []
    for a, b in spans:
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def search(repo=REPO, query="", machine=None, limit=20, offset=0, per_record=5):
    """Segments containing every word of `query` (each as a prefix), grouped by record,
    newest recording first. Returns {query, total, offset, results}: each result is a
    listing row plus `hits` (matching segments in it) and `matches`, the first
    `per_record` of them as {index, start, end, text, marks}; marks are the spans to
    highlight."""
    terms = query_terms(query)
    if not terms:
        return {"query": query, "total": 0, "offset": offset, "results": []}
    match = " ".join(f'"{t}"*' for t in terms)
    where, args = _filters(machine, None, None, None)
    with closing(_db(repo)) as db:
        rows = db.execute(
            f"WITH hits AS (SELECT rowid >> {SHIFT} AS rid, count(*) AS n FROM segs"
            f" WHERE segs MATCH ? GROUP BY rid)"
            f" SELECT records.*, hits.n FROM hits JOIN records ON records.id = hits.rid"
            f" WHERE {where} {ORDER}", [match, *args]).fetchall()
        results = []
        for r in rows[offset:offset + limit]:
            segs = db.execute(
                "SELECT rowid, text, start, end FROM segs WHERE segs MATCH ?"
                " AND rowid BETWEEN ? AND ? ORDER BY rowid LIMIT ?",
                (match, r["id"] << SHIFT, ((r["id"] + 1) << SHIFT) - 1, per_record))
            results.append({**_row(repo, r), "hits": r["n"], "matches": [
                {"index": s["rowid"] & ((1 << SHIFT) - 1), "start": s["start"],
                 "end": s["end"], "text": s["text"], "marks": marks(s["text"], terms)}
                for s in segs]})
    return {"query": query, "total": len(rows), "offset": offset, "results": results}


def transcript(repo, target):
    """One record's transcript: its listing fields plus every segment as {index, start,
    end, text, speaker}, speaker as formats.speaker_of reads it. `target` is a record
    (relative to records/, or absolute) or a catalogued media path; None if no record."""
    record = find_record(repo, target)
    if record is None:
        return None
    data = labels.read_record(repo, record)       # every machine's human labels joined
    rel = relpath_of(repo, record)
    segments = data.get("segments") or []
    fields = {"rel": rel, "machine": rel.split("/")[0], "recorded": recorded_at(rel),
              "media": data.get("media"), "language": data.get("language"),
              "duration": segments[-1]["end"] if segments else None,
              "segments": len(segments), "chars": len(data.get("text", "")),
              "speakers": any((speaker_of(s) or {}).get("name") for s in segments),
              "capture": None}
    return {**_row(repo, fields), "capture": data.get("capture"), "lines": [
        {"index": i, "start": s["start"], "end": s["end"], "text": s.get("text", ""),
         "speaker": speaker_of(s), "probable": probable(s, data.get("voice_groups"))}
        for i, s in enumerate(segments)]}
