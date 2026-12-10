"""Where things live: the code directory, the catalog, and one record per recording.

The records are their own git repo, separate from the code: 1.8 GB of machine-keyed
JSON that BOTH machines write to, while the code has one writer and rides along in
retinue. `STENO_DATA` points at that repo's root - the directory holding `records/`,
`hashes/` and `progress/`. Unset, it is the code repo itself, which is where the data
lived before the split, so nothing changes until a machine is actually pointed
elsewhere.
"""
import os
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:                 # Windows: ponytail: no lock there, one UI per machine
    fcntl = None

# The code directory (the one holding steno.py, config/ and the sentinels), which is
# what every `repo` argument defaults to. Catalog paths go through data_root(repo).
REPO = Path(__file__).resolve().parent.parent

STATE_FILE = ".steno-state.json"      # machine-local scratch, never committed
GEARS_FILE = ".steno.gears"           # gitignored: each machine picks each stage's gear
TURBO_FILE = ".steno.turbo"           # the one gear before .steno.gears; read until replaced
RETRY_FILE = ".steno.retry"           # gitignored: the failure ledger is machine-local
PRIORITY_FILE = ".steno.priority"     # gitignored: absolute paths only mean something here
IGNORE_FILE = ".stenoignore"
IGNORE_SHA_FILE = ".stenoignore-sha"

# sha256 -> record, one file per machine so the two never write the same one.
# Derived data: `steno reindex` rebuilds it from the records themselves.
HASH_DIR = "hashes"

# How far through its backlog each machine is. One file per machine, committed,
# so either machine can answer "how much is left?" for BOTH without reaching
# across the network — which matters most when the other one is asleep.
PROGRESS_DIR = "progress"


def atomic_write(path, data):
    """Write `data` (str or bytes) so a reader or a crash sees the old file or the new
    one, never half of either: a sibling temp file, fsynced, then os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


_held = threading.local()


@contextmanager
def flocked(path):
    """Hold an exclusive flock on `path` (created if missing) for the block: one writer at
    a time across processes (the daemon, `steno ui`, the CLI) and the UI's threads.
    Re-entrant per thread and path, because a second flock from the same process on a new
    descriptor would wait on itself forever."""
    key = str(path)
    held = _held.__dict__.setdefault("paths", set())
    if key in held:
        yield
        return
    with open(path, "a") as f:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)


def data_root(repo):
    """Root of the repo that holds the catalog. Pure: computes a path, never checks."""
    override = os.environ.get("STENO_DATA")
    return Path(override) if override else Path(repo)


def records_dir(repo):
    return data_root(repo) / "records"


def require_records(repo):
    """Call once at startup, never per-record.

    A missing records directory is indistinguishable from `nothing has been
    transcribed yet`: every lookup misses, and the next sweep cheerfully
    re-transcribes the entire catalog. Dying is the only safe response.

    This does NOT catch an existing-but-wrong directory. After pointing a machine
    at new data, check that `steno status` reports the record count you expect.
    """
    root = records_dir(repo)
    if not root.is_dir():
        sys.exit(f"steno: no records directory at {root}\n"
                 f"       STENO_DATA must be the data repo's root (the directory\n"
                 f"       containing records/), or unset to use {Path(repo)}")
    return root


# --- where a record lives -------------------------------------------------

# Characters Windows forbids in a filename that POSIX allows. `%` joins them so
# the encoding stays reversible.
#
# The colon is the one that bites: Windows does not reject `G:raw.json`, it
# silently creates a file named `G` carrying an NTFS alternate data stream named
# `raw.json`, and Test-Path then reports "the given path's format is not
# supported". A record addressed by a raw Windows path would vanish into a
# stream on the PC and be uncheckoutable by git there.
ILLEGAL_IN_COMPONENT = '<>:"|?*%'


def _safe_component(name):
    """Percent-encode anything that cannot survive a filename on either OS."""
    out = "".join(f"%{ord(c):02X}" if c in ILLEGAL_IN_COMPONENT or ord(c) < 32 else c
                  for c in name)
    # Windows silently drops trailing dots and spaces, which would make two
    # distinct recordings collide on one record.
    trimmed = out.rstrip(". ")
    if trimmed != out:
        out = trimmed + "".join(f"%{ord(c):02X}" for c in out[len(trimmed):])
    return out


def record_relpath(machine, media_path):
    """Path of the record for `media_path` on `machine`, relative to records/.

    The media's absolute path is mirrored rather than its basename, because the
    archive is full of duplicate basenames (`output2` appears four times) that
    are distinct recordings. A drive letter becomes a plain directory: the
    colon cannot appear in the stored path at all.

        D:\\media\\clip.mkv    -> <machine>/D/media/clip.mkv.json
        /home/j/x/clip.mkv -> <machine>/home/j/x/clip.mkv.json
    """
    text = str(media_path).replace("\\", "/")
    head, colon, rest = text.partition(":")
    if colon and len(head) == 1 and head.isalpha():
        parts = [head.upper()] + rest.split("/")
    else:
        parts = text.split("/")
    # Dropping "." and ".." keeps a crafted path from escaping records/.
    parts = [_safe_component(p) for p in parts if p not in ("", ".", "..")]
    return "/".join([_safe_component(machine)] + parts) + ".json"


def record_path(repo, machine, media):
    return records_dir(repo) / record_relpath(machine, media)


def _unquote(component):
    out, i = [], 0
    while i < len(component):
        if component[i] == "%" and i + 3 <= len(component):
            try:
                out.append(chr(int(component[i + 1:i + 3], 16)))
                i += 3
                continue
            except ValueError:
                pass
        out.append(component[i])
        i += 1
    return "".join(out)


def media_path_from_relpath(relative):
    """Reverse `record_relpath`, for THIS machine's own records only.

    Only the sweeping machine can do this: whether the first component is a
    drive letter or the start of an absolute POSIX path depends on the platform
    that minted the record, and a machine only ever reverses its own.
    """
    parts = [_unquote(p) for p in relative.split("/")]
    parts[-1] = parts[-1][: -len(".json")]
    if os.name == "nt":
        return parts[0] + ":\\" + "\\".join(parts[1:])
    return "/" + "/".join(parts)


def media_for_record(repo, record, machine):
    """Undo record_relpath: records/<machine>/<mirrored path>.json -> the media path, or
    None for a record name record_relpath could not have written.

    Records arrive over git from the peer, so a name is untrusted: `%2F` or `%2E%2E`
    inside one component would otherwise decode to a path anywhere on this disk. A
    decoded component may hold no separator and be no `.` or `..`, and the path must
    encode back to exactly the record it came from."""
    rel = Path(record).relative_to(records_dir(repo) / machine)
    parts = [_unquote(p) for p in rel.parts]
    parts[-1] = parts[-1][:-len(".json")]
    if any(p in ("", ".", "..") or "/" in p or "\\" in p for p in parts):
        return None
    if len(parts[0]) == 1 and parts[0].isalpha():     # a drive letter became a directory
        media = Path(parts[0] + ":/" + "/".join(parts[1:]))
    else:
        media = Path("/" + "/".join(parts))
    if record_relpath("m", media).split("/", 1)[1] != rel.as_posix():
        return None
    return media


def relpath_of(repo, record):
    """A record's path relative to records/, with forward slashes on every OS."""
    return str(record.relative_to(records_dir(repo))).replace("\\", "/")


def _under(path, root):
    """Is `path` inside `root`? Both are native paths on the machine that owns them.

    realpath, not abspath: on macOS `/var` is a symlink to `/private/var`, so a
    resolved media path compared against an unresolved configured root reports
    "not inside" for a file that plainly is.
    """
    here = os.path.normcase(os.path.realpath(str(path)))
    there = os.path.normcase(os.path.realpath(str(root)))
    return here == there or here.startswith(there.rstrip(os.sep) + os.sep)
