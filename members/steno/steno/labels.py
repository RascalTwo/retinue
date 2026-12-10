"""Human speaker decisions, kept beside the records: `labels/<machine>.json`.

A record belongs to the machine whose directory it is in, and only that machine writes it
(docs/DESIGN.md#identity). A human reviewing a PC meeting from the Mac must not edit the
PC's record — both machines writing one single-line JSON file is a git conflict inside the
JSON, and sync wedges on both. So every human decision goes to an overlay file that only
the deciding machine writes, one per machine like `hashes/<machine>.json`:

    {"labels":  {"<record rel>#<index>": {"guard": {start, end, text}, "speaker": {...},
                                         "at": <unix time>, "by": <machine>}},
     "aliases": {"<old name>": {"name": "<new name>", "at": <unix time>}}}

`guard` pins the decision to the segment it was made on: a re-transcribed segment no
longer matches, and the decision stops applying rather than landing on other words.
Readers join every machine's overlay onto the record (`join`, `read_record`): the newest
matching decision per segment wins, then the renames apply to every name in it.
Stdlib only.
"""

import hashlib
import json

from .formats import set_roster
from .paths import atomic_write, data_root, relpath_of, records_dir
from .state import machine_id

LABELS_DIR = "labels"


def path(repo, machine=None):
    return data_root(repo) / LABELS_DIR / f"{machine or machine_id()}.json"


def read(repo, machine=None):
    """One machine's overlay as stored (empty when it has none). Raises on a corrupt file:
    the owner must never overwrite decisions it could not read."""
    try:
        data = json.loads(path(repo, machine).read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    return {"labels": data.get("labels", {}), "aliases": data.get("aliases", {})}


def dumps(overlay):
    """One key per line, sorted: a decision is a few-line diff, never a rewritten blob."""
    return json.dumps(overlay, ensure_ascii=False, sort_keys=True, indent=0) + "\n"


def write(repo, overlay):
    atomic_write(path(repo), dumps(overlay))


def rekey(repo, old, new):
    """Move this machine's decisions on record `old` to record `new` (both relative to
    records/): the recording moved and `old` is going. Where both have one for a segment
    the newer stays. Returns the overlay's path when it changed, else None. Other
    machines' overlays are theirs to write; adopt bakes their decisions into the new
    record instead (catalog.adopt)."""
    own = read(repo)
    moving = [k for k in own["labels"] if k.rpartition("#")[0] == old]
    for key in moving:
        e = own["labels"].pop(key)
        to = f"{new}#{key.rpartition('#')[2]}"
        if to not in own["labels"] or own["labels"][to]["at"] < e["at"]:
            own["labels"][to] = e
    if not moving:
        return None
    write(repo, own)
    return path(repo)


def guard(seg):
    text = seg.get("text", "").strip().encode("utf-8")
    return {"start": seg["start"], "end": seg["end"],
            "text": hashlib.sha256(text).hexdigest()[:16]}


def entry(seg, speaker, at, by=None):
    """`at` is when the human decided and `by` the machine they decided on: the newest
    decision wins, so it is the decision's time, never the commit's."""
    return {"guard": guard(seg), "speaker": speaker, "at": at, **({"by": by} if by else {})}


def load(repo):
    """Every machine's overlay, merged for joining: {"records": {rel: {index: [entries,
    oldest first]}}, "aliases": {old: newest rename}}. A corrupt file is skipped, so one
    bad overlay cannot hide every transcript."""
    records, aliases = {}, {}
    d = data_root(repo) / LABELS_DIR
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            one = read(repo, f.stem)
        except ValueError:
            continue
        for key, e in one["labels"].items():
            rel, _, index = key.rpartition("#")
            records.setdefault(rel, {}).setdefault(int(index), []).append(e)
        for old, e in one["aliases"].items():
            if old not in aliases or e["at"] > aliases[old]["at"]:
                aliases[old] = e
    for segs in records.values():
        for entries in segs.values():
            entries.sort(key=lambda e: e["at"])
    return {"records": records, "aliases": aliases}


def resolve(aliases, name):
    """Follow renames to the current name. A loop (a rename undone) ends at the newest
    rename in it."""
    chain = [name]
    while chain[-1] in aliases:
        nxt = aliases[chain[-1]]["name"]
        if nxt in chain:
            loop = chain[chain.index(nxt):]
            return aliases[max(loop, key=lambda n: aliases[n]["at"])]["name"]
        chain.append(nxt)
    return chain[-1]


def _rename(seg, aliases):
    sp = seg.get("speaker")
    if sp and sp.get("name") in aliases:
        sp["name"] = resolve(aliases, sp["name"])
        return True
    return False


def renamed(speaker, aliases):
    """A copy of a speaker label with every rename applied, as a reader would show it."""
    seg = {"speaker": dict(speaker)} if speaker else {}
    _rename(seg, aliases)
    return seg.get("speaker")


def join(data, rel, overlay):
    """Apply the overlay to one record's data in place and return it."""
    changed = False
    for index, entries in overlay["records"].get(rel, {}).items():
        segs = data.get("segments") or []
        if index >= len(segs):
            continue
        seg = segs[index]
        hit = next((e for e in reversed(entries) if e["guard"] == guard(seg)), None)
        if hit:
            if hit["speaker"]:
                seg["speaker"] = dict(hit["speaker"])
            else:
                seg.pop("speaker", None)      # a name taken back (review.reset)
            changed = True
    if overlay["aliases"]:
        for seg in data.get("segments") or []:
            changed |= _rename(seg, overlay["aliases"])
    if changed:
        set_roster(data)
    return data


def read_record(repo, record, overlay=None):
    """A record as readers should see it: with every machine's human decisions joined.
    A .json outside records/ (the CLI renders any file it is handed) is returned as is."""
    data = json.loads(record.read_text(encoding="utf-8"))
    try:
        rel = relpath_of(repo, record)
    except ValueError:
        try:
            rel = str(record.resolve().relative_to(records_dir(repo).resolve()))
        except ValueError:
            return data
    return join(data, rel.replace("\\", "/"), overlay or load(repo))
