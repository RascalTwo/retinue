"""Read-side answers: status, progress, recent, absent, duplicates, the event log,
and locating a recording's record. Each returns plain data; the CLI prints it."""

import datetime
import json
import os
import statistics
from pathlib import Path

from .catalog import all_records, publish_progress
from .gitops import _git, commit, sync_health
from .formats import FORMATS
from .labels import read_record
from .paths import (PROGRESS_DIR, REPO, _safe_component, _under, data_root,
                    media_path_from_relpath, record_path, records_dir)
from .state import (MAX_ATTEMPTS, gears, load_config, load_state, on_battery, power,
                    retry_requested, set_aside)
from .sweeper import discover, ignore_patterns, is_ignored


def _backlog(repo, config, stuck):
    """Media under the roots with no record yet, in the order the sweep takes them,
    not counting what was set aside."""
    machine = config["machine"]
    return [str(m) for m in discover(config, repo)
            if str(m) not in stuck and not record_path(repo, machine, m).exists()]


# How much of the queue `status` lists by name.
NEXT_SHOWN = 5


# The config key that says a stage can run on this machine at all; transcribe always can.
ENABLED_BY = {"embed-transcript": "recall", "embed-frames": "recall",
              "speaker-diarization": "diarizen"}


def stages(repo=REPO, config=None):
    """Every stage's gear on this machine, in order, and whether config enables it here."""
    config = config or load_config(repo)
    return [{"stage": stage, "gear": to,
             "enabled": stage not in ENABLED_BY or bool(config.get(ENABLED_BY[stage]))}
            for stage, to in gears(repo).items()]


def status(repo=REPO):
    """Queue depth and its head, the file in hand, pace, failures, gear, last sweep
    and sync health for this machine."""
    config = load_config(repo)
    machine = config["machine"]
    state = load_state(repo)
    root = records_dir(repo) / machine
    stuck = set_aside(state)
    backlog = _backlog(repo, config, stuck)
    timings = state.get("timings", [])
    # An ignored path is off the list now; the next sweep drops it from the ledger.
    patterns = ignore_patterns(config, repo)
    return {
        "machine": machine,
        "records": len(list(root.rglob("*.json"))) if root.is_dir() else 0,
        "absent": absent_here(repo, machine),
        "queued": len(backlog),
        "next": backlog[:NEXT_SHOWN],
        "processing": state.get("processing"),
        # Median of the sweep's own recent timings, or None until it has two. An ETA
        # is queued x this; nothing else here measures throughput.
        "pace": {"seconds_per_file": statistics.median(timings), "files": len(timings)}
                if len(timings) >= 2 else None,
        "waiting": len(state.get("pending", {})),
        "max_attempts": MAX_ATTEMPTS,
        "failed": [{"path": path, "error": failure.get("error", "")}
                   for path, failure in sorted(stuck.items())
                   if not is_ignored(path, patterns)],
        "stages": stages(repo, config),
        "on_battery": on_battery(),
        "power": power(),
        "last_sweep": state.get("last_sweep"),
        "sync": sync_health(repo),
    }


def absent_here(repo, machine):
    """How many of `machine`'s records say `media: absent` now, from the browse index.

    Not the state file's `absent` list: that is mark_absent's own bookkeeping of what it
    has flipped, and it outlives records that consolidation deleted since (249 listed
    against 2 records really absent, 2026-09-25)."""
    from .browse import recordings
    return recordings(repo, machine=_safe_component(machine), status="absent",
                      limit=1)["total"]


def ledger(repo=REPO):
    """This machine's failures and the files still being written, for the UI (the API's
    Ledger). Failures newest first, ignored paths left out (the next sweep drops them).
    Read only: the sweep owns the state file."""
    config = load_config(repo)
    state = load_state(repo)
    patterns = ignore_patterns(config, repo)
    failed = [{"path": path, "error": f.get("error", ""), "count": f.get("count", 0),
               "at": f.get("at"), "set_aside": f.get("count", 0) >= MAX_ATTEMPTS}
              for path, f in state.get("failed", {}).items() if not is_ignored(path, patterns)]
    failed.sort(key=lambda f: -(f["at"] or 0))
    waiting = [{"path": path, "size": w.get("size"), "grew_at": w.get("grew_at")}
               for path, w in sorted(state.get("pending", {}).items())]
    return {"failed": failed, "waiting": waiting, "retry": retry_requested(repo)}


def progress(repo=REPO, publish=True):
    """How much is left — this machine measured live, the others as last published.

    With publish (the CLI), also commits this machine's live numbers so the other
    machine sees them; the API reads only, so a polling screen never writes to git. Returns one row per machine, this one first.
    """
    config = load_config(repo)
    machine = config["machine"]
    root = records_dir(repo) / machine
    done = len(list(root.rglob("*.json"))) if root.is_dir() else 0
    queued = len(_backlog(repo, config, set_aside(load_state(repo))))
    if publish:
        commit(repo, publish_progress(repo, machine, done, queued),
               f"progress: {machine} {done} done, {queued} queued")

    rows = [{"machine": machine, "done": done, "queued": queued, "live": True,
             "as_of": None}]
    directory = data_root(repo) / PROGRESS_DIR
    for path in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        if path.stem == _safe_component(machine):
            continue
        try:
            other = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        # The file carries no timestamp on purpose (see publish_progress); its last
        # commit is when these numbers were published.
        as_of = _git(repo, "log", "-1", "--format=%aI", "--", str(path)).stdout.strip()
        rows.append({"machine": path.stem, "done": other.get("done", 0),
                     "queued": other.get("queued", 0), "live": False,
                     "as_of": as_of or None})
    return rows


def recent(repo=REPO, limit=10):
    """The newest recordings on this machine, newest first.

    Ordered by the media's own timestamp rather than when steno got to it: a
    backlog transcribes in directory order, so record mtime says nothing about
    when the recording was made. Each row: recorded_at (epoch), media, record.
    """
    machine = load_config(repo)["machine"]
    root = records_dir(repo) / machine
    rows = []
    for record in root.rglob("*.json") if root.is_dir() else []:
        media = Path(media_path_from_relpath(
            str(record.relative_to(root)).replace("\\", "/")))
        try:
            when = media.stat().st_mtime
        except OSError:
            when = record.stat().st_mtime          # media gone; fall back
        rows.append((when, media, record))
    return [{"recorded_at": when, "media": str(media), "record": str(record)}
            for when, media, record in sorted(rows, reverse=True)[:limit]]


def absent(repo=REPO):
    """Records whose media is gone, across both machines: [{record, chars}].

    These are kept deliberately — a vanished file never deletes its transcript.
    """
    return [{"record": rel, "chars": len(data.get("text", ""))}
            for rel, data in all_records(repo) if data.get("media") == "absent"]


def duplicates(repo=REPO):
    """Content that exists in more than one place, grouped by sha256.

    Two records for one hash is normal and correct when both files really exist
    — a copy on each machine, say. It is worth reviewing when one side is
    `absent` (`pending_move`), because that is a move that has not consolidated yet.
    """
    by_hash = {}
    for rel, data in all_records(repo):
        if data.get("sha256"):
            by_hash.setdefault(data["sha256"], []).append((rel, data.get("media")))
    return [{"sha256": digest,
             "pending_move": any(media == "absent" for _, media in where),
             "records": [{"record": rel, "media": media} for rel, media in sorted(where)]}
            for digest, where in sorted(by_hash.items()) if len(where) > 1]


# The commit subjects that are catalog events, as opposed to progress, voices and review noise.
EVENTS = r"^(transcribe|adopt|moved|lost|found|drop|reindex|ignore):"


def events(repo=REPO, limit=25):
    """Catalog events from both machines, newest first: [{date, machine, subject}].

    There is no separate log to collect: every change to the catalog is a git
    commit, and the repo is shared, so git history *is* the reconciliation log
    for both machines at once. `machine` is the commit author, which
    `steno install` sets to the machine id.
    """
    done = _git(repo, "log", f"-{limit}", "-E", f"--grep={EVENTS}",
                "--format=%aI%x1f%an%x1f%s")
    return [dict(zip(("date", "machine", "subject"), line.split("\x1f", 2), strict=True))
            for line in done.stdout.splitlines() if line]


def event_line(event):
    """One event as `git log --date=format:%m-%d %H:%M --format=%ad  %<(16,trunc)%an%s`."""
    when = datetime.datetime.fromisoformat(event["date"]).strftime("%m-%d %H:%M")
    name = event["machine"]
    name = name[:14] + ".." if len(name) > 16 else name.ljust(16)
    return f"{when}  {name}{event['subject']}"


def locate(repo, target):
    """Resolve a media path OR a record path to (record_path, status).

    Status is one of ready, queued, not-watched, set-aside. Agents start from the
    recording, not the record. Turning one into the other is `record_path()`, a
    pure function, so accepting both costs almost nothing and removes the whole
    "which json is my meeting?" problem.
    """
    target = Path(target)
    if target.suffix == ".json" and target.is_file():
        return target, "ready"

    config = load_config(repo)
    machine = config["machine"]
    # Absolute but NOT resolved: a record is keyed by the path `discover()`
    # yielded, which is the configured root plus components — so on macOS it says
    # /var/…, and resolving to /private/var/… would look up a record that the
    # sweep never wrote. Symlinked input still finds its record via the fallback.
    key = Path(os.path.abspath(target))
    for candidate in (key, Path(os.path.realpath(target))):
        record = record_path(repo, machine, candidate)
        if record.is_file():
            return record, "ready"
    record = record_path(repo, machine, key)

    patterns = ignore_patterns(config, repo)
    roots = [r for r in config.get("roots", []) if _under(key, r)]
    if not roots or is_ignored(key, patterns):
        return record, "not-watched"

    if str(key) in set_aside(load_state(repo)):
        return record, "set-aside"
    return record, "queued"


def render(repo, target, fmt="txt"):
    """A media or record path in one derived format: (status, text or None).

    Text only when status is "ready"; otherwise the status from `locate()` says why.
    """
    record, found = locate(repo, target)
    if found != "ready":
        return found, None
    return found, FORMATS[fmt](read_record(repo, record))   # human labels joined
