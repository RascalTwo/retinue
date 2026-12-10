"""The catalog's own bookkeeping: the hash index, adoption and consolidation of
identical content, absence, and the per-machine progress files."""

import json
import sys
from pathlib import Path

from . import labels
from .gitops import commit
from .paths import (HASH_DIR, IGNORE_FILE, IGNORE_SHA_FILE, PROGRESS_DIR, REPO,
                    _safe_component, _under, atomic_write, data_root, flocked,
                    media_path_from_relpath, record_path, records_dir, relpath_of)
from .state import load_config, log, read_lines

def _as_list(value):
    """Index entries are lists; tolerate the single string an older one held."""
    return [value] if isinstance(value, str) else list(value)


def hash_index(repo=REPO):
    """sha256 -> [record paths], merged across every machine's index.

    Reading every record to find a hash would mean parsing gigabytes of
    transcript per sweep, so each machine maintains a small index of its own and
    everyone reads all of them. One file per machine, so this cannot conflict.

    A list, not one path: the same content legitimately appears at several paths
    — two copies in one folder tree, or the same recording on both machines —
    and consolidation has to see all of them to know whether any still exists.
    """
    index = {}
    directory = data_root(repo) / HASH_DIR
    if directory.is_dir():
        for path in sorted(directory.glob("*.json")):
            try:
                for digest, where in json.loads(path.read_text(encoding="utf-8")).items():
                    index[digest] = sorted(set(index.get(digest, []) + _as_list(where)))
            except (OSError, ValueError):
                log(f"ignoring unreadable hash index {path.name}")
    return index


def _read_own_index(repo, machine):
    path = data_root(repo) / HASH_DIR / f"{_safe_component(machine)}.json"
    if path.is_file():
        try:
            return path, json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return path, {}


def _index_lock(repo):
    """The lock around this machine's hash index: the sweep and `steno ui` (a drop) both
    read, change and rewrite it. In the code dir, gitignored, beside the other scratch."""
    return flocked(Path(repo) / ".steno-hashes.lock")


def _write_index(path, known):
    atomic_write(path, json.dumps(known, sort_keys=True))


def remember_hash(repo, machine, digest, relpath):
    """Record that `digest` is transcribed at `relpath`, in this machine's index."""
    with _index_lock(repo):
        path, known = _read_own_index(repo, machine)
        known[digest] = sorted(set(_as_list(known.get(digest, [])) + [relpath]))
        _write_index(path, known)
    return path


def forget_hash(repo, machine, relpath):
    """Drop a deleted record from this machine's index, so it stops advertising it."""
    with _index_lock(repo):
        path, known = _read_own_index(repo, machine)
        for digest in list(known):
            remaining = [p for p in _as_list(known[digest]) if p != relpath]
            if remaining:
                known[digest] = remaining
            else:
                del known[digest]
        _write_index(path, known)
    return path


def adopt(repo, machine, media, digest, known, status):
    """Reuse an existing transcript for identical content, instead of redoing it.

    Moving a recording from the Mac to `D:\\media` on a USB drive is a routine
    workflow here, and without this the PC re-transcribes a file the Mac already
    did — same bytes, same hash, minutes of GPU for a transcript that exists.

    The adopting machine still writes its **own** record file, so the two never
    edit the same path and the sync stays conflict-free. Only the transcript is
    copied — where the recording lives is already the record's own path, so
    nothing here names another machine and nothing can go stale when it moves.

    Human decisions travel too: every machine's overlay is joined in, so the new record
    carries them as labels of its own, which this machine may write since it owns the
    record. Otherwise the overlays would name only the old record, and consolidate
    deleting it would orphan them (docs/DESIGN.md#identity).
    """
    source = labels.join(json.loads((records_dir(repo) / known).read_text(encoding="utf-8")),
                         known, labels.load(repo))
    source.pop("locations", None)          # if adopted from an older record
    source["media"] = "unfinalized" if status == "unfinalized" else "present"
    target = record_path(repo, machine, media)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    index = remember_hash(repo, machine, digest,
                          relpath_of(repo, target))
    commit(repo, [target, index], f"adopt: {Path(media).name} (already transcribed)")
    return target


def consolidate(repo, machine, known_hashes):
    """Delete my own records whose content is provably still present elsewhere.

    Moving a recording — Mac to `D:\\media` on a USB drive, or just to another
    folder — otherwise leaves two records for one recording: mine saying absent,
    the new one saying present, both holding the same transcript.

    Deletion requires **positive proof**, never mere absence. That distinction is
    the whole safety argument, and it is what separates this from the pruning
    sweep that would have destroyed 103 records: absence alone is ambiguous (an
    unplugged drive, a renamed folder), so this fires only when a byte-identical
    transcript is confirmed `present` in a record that exists on disk right now.

    A machine only ever deletes inside its own directory, so this cannot conflict
    with the other machine, and git history keeps every deleted record anyway.
    """
    root = records_dir(repo) / machine
    if not root.is_dir():
        return 0
    dropped = 0
    for record in sorted(root.rglob("*.json")):
        mine = relpath_of(repo, record)
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if data.get("media") != "absent" or not data.get("sha256"):
            continue
        for other in known_hashes.get(data["sha256"], []):
            if other == mine:
                continue
            twin = records_dir(repo) / other
            if not twin.is_file():
                continue
            try:
                elsewhere = json.loads(twin.read_text(encoding="utf-8"))
            except ValueError:
                continue
            # Same bytes, and that copy is really there. Safe to drop mine.
            if elsewhere.get("media") == "present" and elsewhere.get("sha256") == data["sha256"]:
                record.unlink()
                index = forget_hash(repo, machine, mine)
                # this machine's decisions on the old record move with it; decisions
                # made before the adopt are in the twin already (adopt)
                overlay = labels.rekey(repo, mine, other)
                commit(repo, [record, index, *([overlay] if overlay else [])],
                       f"moved: {Path(mine).name} -> {other}")
                log(f"consolidated {mine} — the recording now lives at {other}")
                dropped += 1
                break
    return dropped


def mark_absent(repo, machine, state, skip_roots=()):
    """A vanished file never deletes its record — it only flips `media`.

    A pruning sweep would have destroyed 103 records on its first run. The
    record filename already encodes the media path, so this stats files without
    opening any JSON; a record is only read when its state actually changes.
    """
    root = records_dir(repo) / machine
    if not root.is_dir():
        return 0
    absent = set(state.get("absent", []))
    changed = 0
    for record in sorted(root.rglob("*.json")):
        relative = record.relative_to(root).as_posix()
        media = media_path_from_relpath(relative)
        present = Path(media).exists()
        # An absent root is one fault, not thousands of vanished files. Only the
        # absent direction is gated: a file reappearing is never the dangerous case.
        if not present and any(_under(media, r) for r in skip_roots):
            continue
        if present == (relative not in absent):
            continue
        data = json.loads(record.read_text(encoding="utf-8"))
        data["media"] = "present" if present else "absent"
        record.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        commit(repo, record, f"{'found' if present else 'lost'}: {relative}")
        absent.discard(relative) if present else absent.add(relative)
        changed += 1
    state["absent"] = sorted(absent)
    return changed


def all_records(repo=REPO):
    """Every record on every machine, as (relpath, parsed). Scans the catalog."""
    root = records_dir(repo)
    for record in sorted(root.rglob("*.json")):
        try:
            yield (relpath_of(repo, record),
                   json.loads(record.read_text(encoding="utf-8")))
        except ValueError:
            print(f"unreadable: {record}", file=sys.stderr)


def publish_progress(repo, machine, done, queued):
    """Leave this machine's backlog depth where the other one can read it.

    Deliberately carries no timestamp. The Mac sweeps every 60 s, so a field that
    changed every pass would commit 1,440 times a day saying nothing — the file
    must only change when the numbers do.
    """
    path = data_root(repo) / PROGRESS_DIR / f"{_safe_component(machine)}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"done": done, "queued": queued}, sort_keys=True),
                    encoding="utf-8")
    return path



def reindex(repo=REPO):
    """Rebuild this machine's hash index from its own records. Returns (machine, count).

    The index is derived, so it must be reconstructible — otherwise losing it
    silently means re-transcribing everything it would have matched. Reads only
    this machine's records, so it can never write another machine's file.
    """
    machine = load_config(repo)["machine"]
    root = records_dir(repo) / machine
    known = {}
    for record in sorted(root.rglob("*.json")) if root.is_dir() else []:
        try:
            digest = json.loads(record.read_text(encoding="utf-8")).get("sha256")
        except ValueError:
            print(f"unreadable, skipping: {record}", file=sys.stderr)
            continue
        if digest:
            where = relpath_of(repo, record)
            known[digest] = sorted(set(known.get(digest, []) + [where]))
    path = data_root(repo) / HASH_DIR / f"{_safe_component(machine)}.json"
    with _index_lock(repo):
        _write_index(path, known)
    commit(repo, path, f"reindex: {len(known)} hashes for {machine}")
    return machine, len(known)


class NotMine(Exception):
    """A record of another machine's: only its own machine may change it."""


def drop(repo, record):
    """Remove a record so the next sweep reprocesses its media. Returns the record path.

    Raises FileNotFoundError if there is no such record, NotMine if it is another
    machine's: deleting the peer's record while the peer rewrites it is a modify/delete
    conflict that wedges sync (docs/DESIGN.md#identity).
    """
    record = Path(record).resolve()
    if not record.is_file():
        raise FileNotFoundError(record)
    machine = load_config(repo)["machine"]
    # Both sides resolved: the record was, and on macOS /var is a symlink to
    # /private/var, so comparing a resolved path against an unresolved repo root
    # raises "is not in the subpath of".
    own = (records_dir(repo) / _safe_component(machine)).resolve()
    if not record.is_relative_to(own):
        raise NotMine(f"{record} is not {machine}'s record: only its own machine may drop it")
    relative = str(record.relative_to((records_dir(repo)).resolve())).replace("\\", "/")
    record.unlink()
    # Withdraw it from the index too, or this machine keeps advertising a record
    # it no longer has — and the next sweep could adopt the transcript straight
    # back from a twin instead of reprocessing, which is not what drop promises.
    index = forget_hash(repo, machine, relative)
    commit(repo, [record, index], f"drop: {record.name}")
    return record


def ignore_lines(repo, name):
    """The lines of an ignore file (IGNORE_FILE or IGNORE_SHA_FILE): the data repo's, which
    every new entry goes to and both machines share, then the code dir's legacy one, read
    and never written (docs/DESIGN.md#ignoring). Once each; one file when they are one."""
    files = dict.fromkeys([data_root(repo) / name, Path(repo) / name])
    return list(dict.fromkeys(line for f in files for line in read_lines(f)))


def _ignore(repo, name, line, message):
    path = data_root(repo) / name
    if line in ignore_lines(repo, name):
        return False
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    commit(repo, path, message)
    return True


def ignore_pattern(repo, pattern):
    """Never catalog paths matching this glob. True if it was new."""
    return _ignore(repo, IGNORE_FILE, pattern, f"ignore: {pattern}")


def ignore_sha(repo, sha):
    """Ignore this content wherever it appears. True if it was new."""
    return _ignore(repo, IGNORE_SHA_FILE, sha.lower(), f"ignore-sha: {sha[:12]}")
