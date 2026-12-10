"""What a person does to one recording, or to a voice profile, from the UI.

The same library calls the CLI makes (catalog.drop, voices.analyze, ...), with two
things the CLI leaves to its user: each refuses a record this machine does not own
(docs/DESIGN.md#identity: a machine writes only its own files, and only it can reach its
media), and each commits what it wrote, as the sweep does, so nothing is left dirty in
the data repo. A refusal is `Refused(code, message)`.

What writes and then commits (a voice pass, a rename) is all or
nothing: a failed commit puts every file back and unstages it, so a retry starts clean.
None starts while the data repo is wedged mid-merge, when no commit can succeed.
"""

import glob
import json
import os
import shutil
import sys
from pathlib import Path

from . import catalog
from .clips import find_record
from .gitops import commit, git, wedged
from .paths import _safe_component, _under, atomic_write, media_for_record, relpath_of
from .state import load_config, machine_id


class Refused(Exception):
    """An action not taken: `code` for programs, the message for people."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _find(repo, record):
    found = find_record(repo, record)
    if found is None:
        raise Refused("no-such-record", f"no record {record}")
    return found


def _not_mine(owner):
    return f"{owner}'s recording: only {owner} can change it or reach its media"


def describe(repo, record):
    """A record as the Transcript screen's actions need it: whose it is, whether this
    machine may act on it (`why_not` if not), and its media file here."""
    found = _find(repo, record)
    rel = relpath_of(repo, found)
    owner = rel.split("/")[0]
    here = load_config(repo)["machine"]
    mine = owner == _safe_component(here)
    media = media_for_record(repo, found, owner) if mine else None
    exists = bool(media and media.is_file())
    return {"record": rel, "machine": owner, "this_machine": here, "mine": mine,
            "why_not": None if mine else _not_mine(owner),
            "media_path": str(media) if media else None,
            "media_name": media.name if media else rel.rsplit("/", 1)[-1][:-len(".json")],
            "media_exists": exists, "size": media.stat().st_size if media and exists else None,
            "voice_pass": "voice_pass" in json.loads(found.read_bytes())}


def _writable(repo):
    if wedged(repo):
        raise Refused("wedged", "the data repo is stuck mid-merge, so nothing can be "
                      "committed: `steno sync` clears it")


def own(repo, record):
    """(record path, rel, media path) of a record this machine owns, else Refused."""
    found = _find(repo, record)
    rel = relpath_of(repo, found)
    owner = rel.split("/")[0]
    if owner != _safe_component(load_config(repo)["machine"]):
        raise Refused("other-machine", _not_mine(owner))
    media = media_for_record(repo, found, owner)
    if media is None:
        raise Refused("invalid", f"{rel} is not a record steno writes")
    _writable(repo)
    return found, rel, media


def _all_or_nothing(repo, watch, write):
    """`write()` -> (paths, message), then commit exactly those paths; returns (write's
    paths, the commit). On any failure every file `watch()` lists (before and after) is
    put back as it was, one that did not exist is removed, the paths are unstaged, and
    the error is raised: nothing is left half-done for a retry to trip over."""
    before = {p: p.read_bytes() if p.exists() else None for p in watch()}
    try:
        paths, message = write()
        return paths, (commit(repo, paths, message) if paths else None)
    except BaseException:
        touched = {*before, *watch()}
        for path in touched:
            if before.get(path) is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, before[path])
        git(repo, "reset", "-q", "--", *map(str, touched), check=False)
        raise


def _own_profiles(repo):
    """What a rename may write besides the overlay: this machine's profile files."""
    from . import speakers
    d = speakers.profiles_dir(repo)
    return lambda: sorted(d.glob(f"*/{machine_id()}.json"))


def _present(media):
    if not media.is_file():
        raise Refused("media-absent", f"{media} is not on this machine any more")


def drop(repo, record):
    """`steno drop`: the next sweep transcribes it again. Returns the record's rel."""
    found, rel, _ = own(repo, record)
    catalog.drop(repo, found)
    return rel


def delete_media(repo, record, confirm):
    """`steno delete` for a record's media: only when `confirm` is the file's exact name,
    the typed confirmation the CLI's y/N prompt stands for, and only a media file under a
    watched root: a record arrives over git from the peer, so its name alone must not be
    able to aim this at any file on the disk. The record stays; the next sweep marks it
    `media: absent`. On macOS the file goes to the Trash. Returns {path, bytes, trash}."""
    _, _, media = own(repo, record)
    config = load_config(repo)
    if (media.suffix.lower() not in {e.lower() for e in config["media_extensions"]}
            or not any(_under(media, root) for root in config["roots"])):
        raise Refused("outside-roots", f"{media} is not a recording under a watched root")
    _present(media)
    if confirm != media.name:
        raise Refused("not-confirmed", f"type the file name, {media.name}, to delete it")
    size = media.stat().st_size
    trash = discard(media)
    return {"path": str(media), "bytes": size, "trash": str(trash) if trash else None}


def discard(media, volume_trash=None):
    """Delete a media file: on macOS by moving it to a Trash (a free name there if its own
    is taken), so a wrong click can be undone in Finder; elsewhere for good. A file on
    another volume goes to that volume's own Trash, as Finder does, not across devices
    into ~/.Trash (a slow copy); ~/.Trash if that fails. Returns where it went, or None.
    $STENO_TRASH stands in for ~/.Trash; `volume_trash` for _volume_trash."""
    media = Path(media)
    if sys.platform != "darwin":
        media.unlink()
        return None
    home = Path(os.environ.get("STENO_TRASH") or Path.home() / ".Trash")
    home.mkdir(parents=True, exist_ok=True)
    try:
        trash = (volume_trash or _volume_trash)(media, home)
        if trash:
            trash.mkdir(mode=0o700, parents=True, exist_ok=True)
            target = _free_name(trash, media)
            media.rename(target)          # same volume: a rename, never a copy
            return target
    except OSError:
        pass
    target = _free_name(home, media)
    shutil.move(media, target)
    return target


def _volume_trash(media, home):
    """`<volume root>/.Trashes/<uid>` when `media` is on another volume than the Trash
    `home`, else None."""
    if media.stat().st_dev == home.stat().st_dev:
        return None
    root = media.parent
    while not os.path.ismount(root):
        root = root.parent
    return root / ".Trashes" / str(os.getuid())


def _free_name(trash, media):
    target, n = trash / media.name, 1
    while target.exists() or target.is_symlink():
        target, n = trash / f"{media.stem} {n}{media.suffix}", n + 1
    return target


def ignore_media(repo, record):
    """`steno ignore` for exactly this record's media path. Returns (pattern, added)."""
    _, _, media = own(repo, record)
    pattern = glob.escape(media.as_posix())      # a literal path, not a glob
    if pattern.splitlines() != [pattern]:
        raise Refused("invalid", "the file's name holds a line break: it cannot be one "
                                 "line of the ignore file")
    return pattern, catalog.ignore_pattern(repo, pattern)


def voice_pass(repo, record, force=False, factory=None, diarizer=None, reuse=False):
    """`steno voices` for one record: DiariZen's voice groups and the library's suggestions,
    committed. Names no one (docs/SPEAKERS.md#voice-groups). Refused for another machine's
    record, for gone media, and for a record already grouped unless `force`."""
    from . import voices
    found, rel, media = own(repo, record)
    _present(media)
    if "voice_pass" in json.loads(found.read_bytes()) and not force:
        raise Refused("already-grouped", "already grouped: run it again to redo it")
    result = {}

    def write():
        try:
            out = voices.analyze(media, found, repo, load_config(repo), factory=factory,
                                 diarizer=diarizer, reuse=reuse)
        except voices.RecordChanged as changed:
            raise Refused("changed", str(changed)) from None
        groups = out["voice_groups"]
        result.update(record=rel, groups=len(groups),
                      suggested=sorted({g["suggestion"]["name"] for g in groups.values()
                                        if "suggestion" in g}),
                      alone=sum(1 for seg in out.get("segments", []) if seg.get("voice_alone")))
        return [found], f"voices: {media.name} ({len(groups)} groups)"
    _, sha = _all_or_nothing(repo, lambda: [found], write)
    return {**result, "commit": sha}


def rename_person(repo, old, new, new_person=False, dry_run=False):
    """`steno people-rename OLD NEW`, with review's rule for a typed name: one that
    matches a known name ignoring case, spaces and punctuation becomes that spelling (so
    this merges into them), and a name nobody has used needs `new_person` and must look
    like a name. A respelling of OLD itself is taken as typed."""
    from . import review, speakers
    old, new = " ".join(old.split()), " ".join(new.split())
    if not old or not new:
        raise Refused("invalid", "a rename needs both names")
    known = review.names(repo)
    match = next((k for k in known if k != old
                  and speakers.name_key(k) == speakers.name_key(new)), None)
    if match:
        new = match
    elif speakers.name_key(new) != speakers.name_key(old) and not new_person:
        raise Refused("invalid", f"{new!r} is not a name steno knows: check the "
                      "spelling, or say it is a new person")
    if new == old:
        raise Refused("invalid", "that is the name already")
    if not dry_run:
        _writable(repo)
    from . import labels
    changed = {}

    def write():
        changed.update(speakers.rename(repo, old, new, apply=not dry_run))
        return changed["files"], f"people: {old} -> {new}"
    _, sha = _all_or_nothing(repo, lambda: [*_own_profiles(repo)(), labels.path(repo)], write)
    return {"old": old, "new": new, "records": changed["records"],
            "segments": changed["segments"], "profiles": changed["profiles"],
            "dry_run": dry_run, "commit": sha}
