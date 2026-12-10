#!/usr/bin/env python3
"""steno — a deterministic transcription catalog. See docs/DESIGN.md."""

# The CLI and launchd/Task Scheduler entry point: parse, call the library, print.
# The logic lives in the `steno/` package beside this file. `import steno` finds
# that package, not this script, because Python prefers a package directory over
# a same-named module in the same sys.path entry — and this file only ever runs
# as __main__. Pure stdlib, like the package: no venv on the daemon's path.

import argparse
import functools
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from xml.sax.saxutils import escape

import steno
from steno import REPO, actions, capture

# Exit codes an agent can branch on without parsing prose. Anything non-zero
# means "no transcript on stdout", and the code says whether waiting will help.
EXIT_NO_RECORD_YET = 3      # steno knows the file, has not transcribed it yet
EXIT_NOT_WATCHED = 4        # outside every root — steno will never transcribe it
EXIT_SET_ASIDE = 5          # tried and failed repeatedly; waiting will not help

# What the voice pass and review import that the catalog does not (the `speakers` extra).
SPEAKER_PACKAGES = ("numpy", "sherpa_onnx")


def _json(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


def cmd_voices(args, repo):
    """Group a recording's voices with DiariZen and suggest names (docs/SPEAKERS.md#voice-groups).

    Names no one: a human names each group in review. Committed, and refused for another
    machine's record.
    """
    failed = 0
    for target in args.paths:
        media = Path(target).expanduser()
        print(f"{media.name}: grouping voices", flush=True)
        try:
            out = actions.voice_pass(repo, str(media), force=args.force or args.regroup,
                                     reuse=args.regroup)
        except actions.Refused as no:
            print(f"{media.name}: {no}" + (" (--force to redo)" if no.code == "already-grouped"
                                           else ""), file=sys.stderr)
            failed += 1
            continue
        hints = ", ".join(out["suggested"]) or "none"
        print(f"{media.name}: {out['groups']} voice groups, {out['alone']} overlapping lines "
              f"(optional in review; unnamed if skipped); suggested: {hints}")
    return 1 if failed else 0


def cmd_people_rename(args, repo):
    """Rename a person everywhere: one correction reaches every recording and the voice
    library, because labels and profiles are keyed on the person, not a spelling."""
    try:
        out = actions.rename_person(repo, args.old, args.new, new_person=args.new_person,
                                    dry_run=args.dry_run)
    except actions.Refused as no:
        print(f"steno people-rename: {no}", file=sys.stderr)
        return 1
    verb = "would change" if args.dry_run else "changed"
    print(f"{verb}: {out['segments']} segments in {out['records']} records, "
          f"{out['profiles']} profile(s)")
    return 0


def cmd_scorecard(args, repo):
    """How well the voice library knows each person, graded against the names reviews gave
    (docs/SPEAKERS.md#scorecard)."""
    from steno import voices
    rows = voices.scorecard(repo)
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    print(f"{'person':<28} {'recs':>4} {'lines':>5} {'right':>5} {'unnamed':>7} {'misnamed':>8} {'wrongly theirs':>14}")
    for r in rows:
        grade = (f"{r['right']:>5} {r['unnamed']:>7} {r['misnamed']:>8}" if r["testable"]
                 else f"{'one recording only':>22}")
        print(f"{r['name']:<28} {r['recordings']:>4} {r['lines']:>5} {grade} {r['wrongly_theirs']:>14}")
    return 0


def cmd_review(args, repo):
    """A review session on one recording's voices, committed once (docs/SPEAKERS.md#review)."""
    from steno import review
    try:
        if args.action == "start":
            out = review.start(repo, args.record)
        elif args.action == "status":
            out = review.status(repo)
        elif args.action == "undo":
            out = review.undo(repo)
        elif args.action == "discard":
            out = review.discard(repo)
        elif args.action == "commit":
            out = review.commit(repo)
        elif args.action == "enrol-deferred":
            out = review.enrol_deferred(repo)
            if args.json:
                return _json(out)
            print(out["message"] + (f"\n  commit {out['commit']}" if out["commit"] else ""))
            for miss in out["not_enrolled"]:
                print(f"  not enrolled: {miss['name']} ({miss['item']}): {miss['reason']}")
            return 0
        elif args.action == "reset":
            out = review.reset(repo, args.record)
            if args.json:
                return _json(out)
            print(f"reset: {out['labels']} names and {out['voiceprints']} voiceprints taken back"
                  + (f"\n  commit {out['commit']}" if out["commit"] else " (nothing to take back)"))
            return 0
        elif args.action == "names":
            names = review.names(repo, args.record)
            return _json(names) if args.json else print("\n".join(names)) or 0
        else:
            out = review.act(repo, args.item, args.action, getattr(args, "name", None),
                             new=getattr(args, "new", False))
    except review.ReviewError as exc:
        print(f"steno review: {exc}", file=sys.stderr)
        return 1
    if args.json:
        return _json(out)
    if args.action == "commit":
        print(f"{out['message']}" + (f"\n  commit {out['commit']}" if out["commit"] else
                                      "\n  nothing to commit"))
        for miss in out["not_enrolled"]:
            print(f"  not enrolled: {miss['name']} ({miss['item']}): {miss['reason']}")
        for item in out["stale"]:
            print(f"  stale, left alone: {item} (the segment changed since start)")
        return 0
    if not out["open"]:
        print("no review session open" + (" (discarded)" if args.action == "discard" else ""))
        return 0
    for it in out["items"]:
        sp = it["speaker"] or {}
        sug = it.get("suggestion")
        now = sp.get("name") or (f"sounds like {sug['name']} ({sug['score']})" if sug else "?")
        if it.get("group"):
            now = f"{it['group']}: {now}"
        d = it["decision"]
        mark = f"{d['action']}{' ' + d['name'] if d['name'] else ''}" if d else "-"
        print(f"{it['n']:4d}  {it['kind']:<8} {now:<28} {mark:<20} "
              f"{it['text'][:60]}")
    counts = ", ".join(f"{v} {k}" for k, v in out["counts"].items() if v)
    print(f"\n{len(out['items'])} item(s): {counts or 'none'}   session: {out['path']}")
    return 0


def cmd_status(args, repo):
    s = steno.status(repo)
    if args.json:
        return _json(s)
    last = s["last_sweep"]
    print(f"machine    {s['machine']}")
    print(f"records    {s['records']}  ({s['absent']} with media absent)")
    print(f"queued     {s['queued']} not yet transcribed")
    for name in s["next"]:
        print(f"           next: {Path(name).name}")
    if s["processing"]:
        now = s["processing"]
        print(f"now        {Path(now['path']).name}  (since "
              f"{time.strftime('%H:%M:%S', time.localtime(now['since']))})")
    if s["pace"]:
        each = s["pace"]["seconds_per_file"]
        print(f"pace       {each:.0f}s per file (median of the last {s['pace']['files']}); "
              f"about {each * s['queued'] / 3600:.1f} h to go")
    print(f"waiting    {s['waiting']} not finished writing")
    print(f"failed     {len(s['failed'])} set aside after {s['max_attempts']} attempts"
          f"{'  (steno retry to requeue)' if s['failed'] else ''}")
    for failure in s["failed"][:5]:
        print(f"           {Path(failure['path']).name}: {failure['error'][:70]}")
    print_stages(s["stages"], s["on_battery"], "gears      ")
    print(f"last sweep {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(last)) if last else 'never'}")
    print(f"sync       {s['sync']}")
    return 0


def cmd_capture(args, repo):
    """What the call-audio track and the screen carried. Any media file, catalogued or not.
    Silent or black is information, not failure: non-zero only when the file is missing."""
    if not Path(args.media).is_file():
        sys.exit(f"steno capture: no such file: {args.media}")
    out = capture.assess(args.media)
    if args.json:
        _json(out)
    else:
        for name, fraction, what in (("remote", "remote_silent", "silent"),
                                     ("video", "video_black", "black")):
            share = "" if out[fraction] is None else f"  ({out[fraction]:.0%} {what})"
            print(f"{name:<7} {out[name]}{share}")
    return 0


def cmd_sweep(args, repo):
    count = steno.sweep(repo, limit=args.limit)
    steno.log(f"sweep done — {count} recorded")
    from steno import embed
    embed.spawn(repo)
    return 0


def cmd_embed(args, repo):
    """Bring recall's search-by-meaning store level with the catalog (see steno/embed.py)."""
    from steno import embed
    cmd = embed.command(repo)
    if cmd is None:
        sys.exit('steno embed: recall is not enabled here (config "recall")')
    sync = {"transcripts": embed.sync, "frames": embed.sync_frames}
    out = {}
    for part in [args.part] if args.part else embed.PARTS:
        done = out[part] = embed.locked(functools.partial(sync[part], repo, cmd), part)
        if done is None:
            print(f"steno embed {part}: already running")
        elif not args.json:
            steno.log(f"embed {part}: {done['put']} put, {done['dropped']} dropped ({done['held']} held before)")
    return _json(out) if args.json else 0


def cmd_render(args, repo):
    status, text = steno.render(repo, args.record, args.format)
    if text is not None:
        sys.stdout.write(text)
        return 0

    reasons = {
        "queued": (EXIT_NO_RECORD_YET,
                   "not transcribed yet — steno is watching it; try again shortly"),
        "not-watched": (EXIT_NOT_WATCHED,
                        "outside every watched root (or ignored) — steno will never "
                        "transcribe this; use transcribe-media directly"),
        "set-aside": (EXIT_SET_ASIDE,
                      f"failed {steno.MAX_ATTEMPTS} times and was set aside — see `steno status`; "
                      "`steno retry` requeues it"),
    }
    code, why = reasons[status]
    print(f"steno render: {args.record}: {why}", file=sys.stderr)
    return code


def cmd_clip(args, repo):
    """Cut a clip as the UI's audio player gets it: WAV to -o, or to stdout."""
    from steno import clips
    if args.output is None and sys.stdout.isatty():
        sys.exit("steno clip: that is WAV audio; pass -o FILE or redirect stdout")
    try:
        data, used = clips.clip(repo, args.record, args.start, args.end, args.track,
                                uncatalogued=True)
    except ValueError as bad:
        sys.exit(f"steno clip: {bad}")
    except clips.ClipError as failed:
        print(f"steno clip: {failed.reason}: {failed}", file=sys.stderr)
        return failed.exit_code
    if used != args.track:
        print(f"steno clip: no {args.track} track in this recording; this is the mix",
              file=sys.stderr)
    if args.output is None:
        sys.stdout.buffer.write(data)
    else:
        args.output.write_bytes(data)
    return 0


def cmd_ignore(args, repo):
    added = steno.ignore_pattern(repo, args.pattern)
    print(f"{'added' if added else 'already present'}: {args.pattern}")
    return 0


def cmd_ignore_sha(args, repo):
    added = steno.ignore_sha(repo, args.sha)
    print(f"{'added' if added else 'already present'}: {args.sha.lower()}")
    return 0


def cmd_drop(args, repo):
    try:
        record = steno.drop(repo, args.record)
    except FileNotFoundError as missing:
        sys.exit(f"no such record: {missing}")
    except steno.catalog.NotMine as theirs:
        sys.exit(f"steno drop: {theirs}")
    print(f"dropped {record} — the next sweep will reprocess the file")
    return 0


def cmd_delete(args, repo):
    media = args.file.resolve()
    if not media.is_file():
        sys.exit(f"no such file: {media}")
    size = media.stat().st_size / 1048576
    if not args.yes:
        answer = input(f"delete {media} ({size:,.0f} MB) from disk? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("cancelled")
            return 1
    trash = actions.discard(media)
    print(f"moved {media} to {trash}" if trash else f"deleted {media}")
    print("its record survives and the next sweep will mark it media: absent")
    return 0


def daemon_definition(template, **values):
    """A plist or Task Scheduler XML template filled in. Every value is XML-escaped: a
    path holding & or < would otherwise leave a file launchd cannot parse."""
    return template.format(**{k: escape(str(v)) for k, v in values.items()})


def cmd_install(args, repo):
    python = sys.executable
    script = str(repo / "steno.py")
    # Captured now and baked into the daemon definition: a scheduler starts jobs
    # with a minimal environment, and the tools live in Homebrew.
    path = os.environ.get("PATH", "")

    # Repo-local only, so it does not touch the global git identity. Without it
    # both machines commit under the same name and `steno log` — which is just
    # git history, shared by both — cannot tell you which machine did what.
    machine = steno.load_config(repo)["machine"]
    steno.git(repo, "config", "user.name", machine)
    steno.git(repo, "config", "user.email", f"steno@{machine}")
    print(f"commits from this machine are attributed to '{machine}'")
    missing = [t for t in ("ffprobe", "ffmpeg") if not shutil.which(t)]
    if missing:
        sys.exit(f"steno install: {', '.join(missing)} not on PATH — "
                 "install them first, or the daemon will inherit a PATH without them")

    # Sweep everywhere; sync only on the machine that drives the other. Scheduling
    # sync on the laptop would burn battery running a job the desktop already does
    # — and a laptop cannot keep a schedule it sleeps through.
    jobs = [("sweep", "com.steno.sweep.plist", "steno-sweep-task.xml", "steno-sweep", "60s on macOS, 1h on Windows")]
    if steno.load_config(repo).get("sync_peer"):
        jobs.append(("sync", "com.steno.sync.plist", "steno-sync-task.xml", "steno-sync", "5m"))
    else:
        print("no sync_peer in this machine's config — not installing sync;")
        print("  the peer drives this machine's sync over SSH.")

    if sys.platform == "darwin":
        for _, plist, _, _, every in jobs:
            template = (repo / "daemon" / plist).read_text(encoding="utf-8")
            target = Path.home() / "Library" / "LaunchAgents" / plist
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                daemon_definition(template, python=python, steno=script, repo=repo, path=path,
                                  data=steno.data_root(repo)),
                encoding="utf-8")
            subprocess.run(["launchctl", "unload", str(target)], capture_output=True)
            loaded = subprocess.run(["launchctl", "load", str(target)],
                                    capture_output=True, text=True)
            if loaded.returncode != 0:
                sys.exit(f"launchctl load failed for {plist}: {loaded.stderr.strip()}")
            print(f"installed {target}  (every {every})")
            print("  remove with: launchctl unload " + str(target))
        return 0
    if os.name == "nt":
        for _, _, xml, task, every in jobs:
            template = (repo / "daemon" / xml).read_text(encoding="utf-8")
            target = repo / "daemon" / xml.replace(".xml", ".generated.xml")
            # {user} feeds the S4U principal — see the comment in the XML. It must be
            # the qualified MACHINE\user form; a bare username is not a valid UserId.
            target.write_text(
                daemon_definition(template, python=python, steno=script, repo=repo, path=path,
                                  data=steno.data_root(repo),
                                  user=f"{os.environ['COMPUTERNAME']}\\{os.environ['USERNAME']}"),
                encoding="utf-16")
            created = subprocess.run(
                ["schtasks", "/Create", "/TN", task, "/XML", str(target), "/F"],
                capture_output=True, text=True)
            if created.returncode != 0:
                sys.exit(f"schtasks failed for {task}: "
                         f"{created.stdout.strip()} {created.stderr.strip()}")
            print(f"installed scheduled task '{task}' (every {every})")
            print(f"  remove with: schtasks /Delete /TN {task} /F")
        return 0
    sys.exit(f"steno install: no daemon definition for {sys.platform}")


def cmd_sync(args, repo):
    return steno.sync(repo)


def _bar(done, total, width=28):
    filled = 0 if not total else round(width * done / total)
    return "[" + "#" * filled + "." * (width - filled) + "]"


def cmd_progress(args, repo):
    """How much is left — this machine measured live, the other as last published.

    Answers the only question worth asking mid-backlog: is there one recording
    to go or seven thousand?
    """
    rows = steno.progress(repo)
    if args.json:
        return _json(rows)
    grand_done = grand_queued = 0
    for row in rows:
        did, left = row["done"], row["queued"]
        total = did + left
        pct = 100.0 if not total else 100.0 * did / total
        live = "  (live)" if row["live"] else f"  (as of {row['as_of'] or 'unknown'})"
        print(f"{row['machine']:<22} {_bar(did, total)} {pct:5.1f}%   "
              f"{did:,} done, {left:,} to go{live}")
        grand_done += did
        grand_queued += left

    total = grand_done + grand_queued
    print(f"\n{'TOTAL':<22} {_bar(grand_done, total)} "
          f"{(100.0 if not total else 100.0 * grand_done / total):5.1f}%   "
          f"{grand_done:,} of {total:,} recordings")
    if grand_queued:
        print(f"{grand_queued:,} still to transcribe")
    return 0


def cmd_recent(args, repo):
    """The newest recordings, so an agent can act on "the meeting that just happened"."""
    rows = steno.recent(repo, limit=args.limit)
    if args.json:
        return _json(rows)
    for row in rows:
        print(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(row['recorded_at']))}  "
              f"{row['media']}")
    if not rows:
        print("no recordings transcribed on this machine yet", file=sys.stderr)
    return 0


def _clock(seconds):
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _listing(row):
    flags = "".join(f"  [{f}]" for f, on in (("absent", row["media"] == "absent"),
                                              ("speakers", row["speakers"])) if on)
    return f"{(row['recorded'] or '?').replace('T', ' ')[:16]:<16}  {row['machine']}  {row['record']}{flags}"


def cmd_recordings(args, repo):
    """Every machine's recordings, newest first, filtered and paged."""
    from steno import browse
    try:
        out = browse.recordings(repo, args.machine, args.since, args.until, args.status,
                                args.limit, args.offset)
    except ValueError as bad:
        sys.exit(f"steno recordings: {bad}")
    if args.json:
        return _json(out)
    for row in out["records"]:
        print(_listing(row))
    shown = len(out["records"])
    print(f"\n{args.offset + 1 if shown else 0}-{args.offset + shown} of {out['total']}")
    return 0


def cmd_search(args, repo):
    """Full-text search over every transcript: matching segments, grouped by recording."""
    from steno import browse
    if args.meaning:
        return _search_meaning(args, repo)
    out = browse.search(repo, args.query, args.machine, args.limit, args.offset)
    if args.json:
        return _json(out)
    for result in out["results"]:
        print(f"{_listing(result)}  ({result['hits']} hit(s))")
        for seg in result["matches"]:
            print(f"    {_clock(seg['start'])}  {seg['text'].strip()}")
    print(f"{out['total']} recording(s) match" if out["total"] else "no matches")
    return 0


def _search_meaning(args, repo):
    from steno import embed
    cmd = embed.command(repo)
    if cmd is None:
        sys.exit('steno search --meaning: recall is not enabled here (config "recall")')
    if args.machine or args.offset:
        sys.exit("steno search --meaning: --machine and --offset are keyword-search only")
    hits = embed.search(repo, cmd, args.query, args.limit)
    if args.json:
        return _json({"results": hits})
    for h in hits:
        print(f"{h['name']}  @{_clock(h['start'] or 0)}\n    {h['text'][:200].strip()}")
    return 0 if hits else (print("no matches") or 0)


def cmd_transcript(args, repo):
    """One recording's segments, timestamped, with who spoke and on what evidence."""
    from steno import browse
    from steno.formats import speaker_label
    out = browse.transcript(repo, args.record)
    if out is None:
        print(f"steno transcript: {args.record}: no such record", file=sys.stderr)
        return EXIT_NOT_WATCHED
    if args.json:
        return _json(out)
    print(_listing(out))
    for line in out["lines"]:
        label = speaker_label({"speaker": line["speaker"]})
        print(f"{_clock(line['start'])}  {label}{line['text'].strip()}")
    return 0


def cmd_absent(args, repo):
    """Recordings whose media is gone, across both machines.

    This is the list to review when you want to know what you have transcripts
    for but no longer have the video.
    """
    found = steno.absent(repo)
    if args.json:
        return _json(found)
    for row in found:
        print(f"{row['chars']:>9,} chars  {row['record']}")
    print(f"\n{len(found)} record(s) with no media" if found else "nothing is absent")
    return 0


def cmd_duplicates(args, repo):
    """Content that exists in more than one place, grouped by sha256."""
    shared = steno.duplicates(repo)
    if args.json:
        return _json(shared)
    for group in shared:
        print(f"{group['sha256'][:12]}"
              f"{'   (a move still to consolidate)' if group['pending_move'] else ''}")
        for where in group["records"]:
            print(f"    [{where['media'] or '?'}] {where['record']}")
    print(f"\n{len(shared)} recording(s) in more than one place"
          if shared else "no content is duplicated")
    return 0


def cmd_log(args, repo):
    """Catalog events from both machines, newest first."""
    found = steno.events(repo, limit=args.limit)
    if args.json:
        return _json(found)
    print("\n".join(steno.event_line(e) for e in found) or "no catalog events yet")
    return 0


def cmd_reindex(args, repo):
    machine, count = steno.reindex(repo)
    print(f"indexed {count} record(s) for {machine}")
    return 0


def cmd_first(args, repo):
    """Nominate recordings for the next sweep to take before anything else.

    It jumps the queue, it does not preempt: a sweep already running will finish
    the file it is on, and will only consult this list when it next starts. Ask
    the scheduler for that (`Start-ScheduledTask` / `launchctl kickstart`) rather
    than running python yourself.
    """
    added = []
    if args.clear:
        steno.clear_priority(repo)
    elif args.file:
        try:
            added, _ = steno.add_priority(repo, args.file)
        except FileNotFoundError as missing:
            sys.exit(f"no such file: {missing}")
    existing = steno.priority_list(repo)
    if args.json:       # the list after whatever was asked, as the UI's /api/first answers
        return _json([{"path": line, "present": present} for line, present in existing])
    if args.clear:
        print("priority list cleared")
        return 0

    if not args.file:
        if not existing:
            print("priority list is empty")
            return 0
        print(f"{len(existing)} recording(s) queued to go first:")
        for line, present in existing:
            print(f"  {'' if present else '[MISSING] '}{line}")
        return 0

    for target in added:
        print(f"queued first: {target}")
    if not added:
        print("already on the list; nothing changed")
    print(f"{len(existing)} recording(s) will be taken before anything else, "
          f"on the next sweep. Trigger one with the scheduler if you do not want to wait.")
    return 0


def cmd_retry(args, repo):
    """Ask the next sweep to requeue what was set aside (see steno.request_retry)."""
    failures = steno.request_retry(repo, [str(Path(f).expanduser().absolute())
                                          for f in args.paths] or None)
    if not failures:
        print("nothing has failed — the next sweep will clear the ledger anyway")
        return 0
    print(f"requeued {failures} file(s) — the next sweep will try them again")
    return 0


def print_stages(stages, battery, first=""):
    """One line per stage: its gear, and why it is not running when that is not obvious."""
    from steno.report import ENABLED_BY
    for i, s in enumerate(stages):
        why = (f'not enabled here: config "{ENABLED_BY[s["stage"]]}"'
               if not s["enabled"] else
               "paused: on battery" if s["gear"] == "normal" and battery else "")
        print(f"{first if i == 0 else ' ' * len(first)}{s['stage']:<20} {s['gear']:<7}"
              f"{'  (' + why + ')' if why else ''}".rstrip())


def cmd_gear(args, repo):
    """Show every stage's gear on this machine, or set one stage's."""
    if (args.stage is None) != (args.gear is None):
        sys.exit("steno gear: give a stage and a gear, or neither")
    if args.stage:
        steno.set_gear(args.stage, args.gear, repo)
    stages = steno.stages(repo)
    if args.json:
        return _json(stages)
    print_stages(stages, steno.on_battery())
    if args.stage:
        print(f"  the daemon follows it from its next file ({args.stage}: {args.gear}).")
    return 0


def cmd_merge(args, repo):
    sys.exit("steno merge: deferred until a case actually appears (see DESIGN.md)")


def cmd_ui(args, repo):
    """Serve the HTTP API (and the built web UI, if any) on 127.0.0.1, then open it.

    The only command that needs the `ui` extra, so the import stays in here: the
    daemon's `steno.py sweep` must never load FastAPI.
    """
    try:
        import uvicorn

        from steno.api import create_app
    except ImportError as exc:
        print(f"steno ui needs the ui extra ({exc}).\n"
              "  uv sync --extra ui            # in this directory\n"
              "  python3 -m pip install fastapi uvicorn", file=sys.stderr)
        return 2
    url = f"http://127.0.0.1:{args.port}/"
    if not (repo / "web" / "dist").is_dir():
        print("steno ui: no web/dist, so the API only. Build the page with\n"
              "  npm --prefix web ci && npm --prefix web run build", file=sys.stderr)
    if not args.no_open:
        import threading
        import webbrowser
        threading.Timer(1.0, webbrowser.open, [url]).start()
    print(f"steno ui on {url}  (Ctrl-C to stop)", flush=True)
    uvicorn.run(create_app(repo), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="steno", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def read_only(p):
        p.add_argument("--json", action="store_true",
                       help="print the same data as JSON, for scripts and the UI")

    p = sub.add_parser("sweep", help="one pass: find new media and transcribe it")
    p.add_argument("--limit", type=int, default=None, help="stop after N recordings")
    p.set_defaults(run=cmd_sweep)

    p = sub.add_parser("embed", help="sync recall (search by meaning) with the catalog: transcripts, then frames")
    p.add_argument("part", nargs="?", choices=("transcripts", "frames"), help="only this half")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_embed)

    p = sub.add_parser("capture", help="did the call-audio track and the screen carry anything? (any file)")
    p.add_argument("media")
    read_only(p)
    p.set_defaults(run=cmd_capture)

    p = sub.add_parser("voices", help="group a recording's voices (DiariZen); names no one")
    p.add_argument("paths", nargs="+", help="media files already in the catalog")
    p.add_argument("--force", action="store_true", help="redo a recording already grouped")
    p.add_argument("--regroup", action="store_true",
                   help="redo the groups from DiariZen's cached turns (seconds, no GPU)")
    p.set_defaults(run=cmd_voices)

    p = sub.add_parser("people-rename", help="rename a person everywhere: labels and voice library")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--new-person", action="store_true",
                   help="NEW is a person steno has not seen, not a typo of a known name")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(run=cmd_people_rename)

    p = sub.add_parser("scorecard", help="how well the voice library knows each person")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_scorecard)

    p = sub.add_parser("review", help="name a recording's voices, committed as one change")
    acts = p.add_subparsers(dest="action", required=True)
    a = acts.add_parser("start", help="a session on one recording's voice groups")
    a.add_argument("record", help="a record, relative to records/ (grouped by `steno voices`)")
    for name, text in (("status", "the session's items and decisions"),
                       ("commit", "apply every decision and enrol, in one git commit"),
                       ("discard", "drop the session; the catalog is untouched"),
                       ("undo", "take back the last decision"),
                       ("enrol-deferred", "enrol human labels whose voiceprint is not in "
                        "any profile yet (the model or the PC was missing at commit)")):
        acts.add_parser(name, help=text)
    a = acts.add_parser("reset", help="take back every name this machine gave a recording, and "
                        "its voiceprints from it, in one commit")
    a.add_argument("record", help="a record, relative to records/")
    a = acts.add_parser("names", help="names to choose from: profiles, this session's, "
                        "and a record's")
    a.add_argument("--record", help="a record, relative to records/")
    a = acts.add_parser("confirm", help="this voice or line is the suggested (or given) person")
    a.add_argument("item", help="item number from status, or any segment's id "
                   "(<record>#<index>: joins the session, starting one if none is open)")
    a.add_argument("name", nargs="?")
    a.add_argument("--new", action="store_true", help="NAME is a new person, not a typo")
    a = acts.add_parser("rename", help="this voice or line is someone else")
    a.add_argument("item")
    a.add_argument("name")
    a.add_argument("--new", action="store_true", help="NAME is a new person, not a typo")
    for name, text in (("several", "several people, or can't tell (a voice: split it into lines)"),
                       ("reject", "not a person: noise, music, a video playing"),
                       ("unknown", "a person, but nobody you can name: never asked again, never enrolled")):
        acts.add_parser(name, help=text).add_argument("item")
    for a in acts.choices.values():
        read_only(a)
    p.set_defaults(run=cmd_review)

    p = sub.add_parser("status", help="queue depth, backlog, last sweep")
    read_only(p)
    p.set_defaults(run=cmd_status)

    p = sub.add_parser("render", help="write a derived format to stdout")
    p.add_argument("record", type=Path,
                   help="a record .json OR the media file itself")
    p.add_argument("--format", choices=sorted(steno.FORMATS), default="txt")
    p.set_defaults(run=cmd_render)

    p = sub.add_parser("clip", help="a recording's audio from START to END seconds, as WAV")
    p.add_argument("record", type=Path, help="a record .json OR the media file itself")
    p.add_argument("start", type=float)
    p.add_argument("end", type=float)
    p.add_argument("--track", choices=("mix", "remote", "mic"), default="mix",
                   help="OBS track: mix (1), remote = screen capture (2), mic (3)")
    p.add_argument("-o", "--output", type=Path, help="write here instead of stdout")
    p.set_defaults(run=cmd_clip)

    p = sub.add_parser("ignore", help="never catalog paths matching this glob")
    p.add_argument("pattern")
    p.set_defaults(run=cmd_ignore)

    p = sub.add_parser("ignore-sha", help="ignore this content wherever it appears")
    p.add_argument("sha")
    p.set_defaults(run=cmd_ignore_sha)

    p = sub.add_parser("drop", help="remove a record so the next sweep reprocesses it")
    p.add_argument("record", type=Path)
    p.set_defaults(run=cmd_drop)

    p = sub.add_parser("delete", help="delete the media file on disk")
    p.add_argument("file", type=Path)
    p.add_argument("--yes", action="store_true", help="skip the confirmation")
    p.set_defaults(run=cmd_delete)

    p = sub.add_parser("first", help="take these recordings before anything else next sweep")
    p.add_argument("file", type=Path, nargs="*", help="media file(s); omit to list the queue")
    p.add_argument("--clear", action="store_true", help="empty the list")
    read_only(p)
    p.set_defaults(run=cmd_first)

    p = sub.add_parser("retry", help="requeue files that were set aside after failing")
    p.add_argument("paths", nargs="*", help="just these files (as status lists them); "
                   "omit for all")
    p.set_defaults(run=cmd_retry)

    p = sub.add_parser("sync", help="exchange records with the other machine")
    p.set_defaults(run=cmd_sync)

    p = sub.add_parser("reindex", help="rebuild this machine's sha256 index")
    p.set_defaults(run=cmd_reindex)

    p = sub.add_parser("recent", help="newest recordings, newest first")
    p.add_argument("-n", "--limit", type=int, default=10)
    read_only(p)
    p.set_defaults(run=cmd_recent)

    p = sub.add_parser("recordings", help="every machine's recordings, filtered, newest first")
    p.add_argument("--machine", help="only this machine's records")
    p.add_argument("--since", help="recorded on or after YYYY-MM-DD (from the file name)")
    p.add_argument("--until", help="recorded on or before YYYY-MM-DD")
    p.add_argument("--status", choices=("transcribed", "absent", "has-speakers"))
    p.add_argument("-n", "--limit", type=int, default=50)
    p.add_argument("--offset", type=int, default=0)
    read_only(p)
    p.set_defaults(run=cmd_recordings)

    p = sub.add_parser("search", help="full-text search over every transcript")
    p.add_argument("query", help="words; each matches as a word prefix, all must match")
    p.add_argument("--machine", help="only this machine's records")
    p.add_argument("-n", "--limit", type=int, default=20, help="recordings per page")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--meaning", action="store_true",
                   help="search by meaning and keyword together, through recall")
    read_only(p)
    p.set_defaults(run=cmd_search)

    p = sub.add_parser("transcript", help="one recording's segments with timestamps and speakers")
    p.add_argument("record", help="a record (relative to records/, or absolute) OR the media file")
    read_only(p)
    p.set_defaults(run=cmd_transcript)

    p = sub.add_parser("progress", help="how much is left, on both machines")
    read_only(p)
    p.set_defaults(run=cmd_progress)

    p = sub.add_parser("absent", help="recordings with a transcript but no media")
    read_only(p)
    p.set_defaults(run=cmd_absent)

    p = sub.add_parser("duplicates", help="content that exists in more than one place")
    read_only(p)
    p.set_defaults(run=cmd_duplicates)

    p = sub.add_parser("log", help="catalog events from both machines, newest first")
    p.add_argument("-n", "--limit", type=int, default=25, help="how many events")
    read_only(p)
    p.set_defaults(run=cmd_log)

    p = sub.add_parser("gear", help="each stage off, normal or turbo on this machine, or show them")
    p.add_argument("stage", nargs="?", choices=steno.STAGES)
    p.add_argument("gear", nargs="?", choices=steno.GEARS,
                   help="off: the daemon never runs it; normal: paused on battery, low "
                        "priority; turbo: on battery too, normal priority")
    read_only(p)
    p.set_defaults(run=cmd_gear)

    p = sub.add_parser("install", help="place the daemon definition for this platform")
    p.set_defaults(run=cmd_install)

    p = sub.add_parser("merge", help="fold two records that are the same recording")
    p.add_argument("records", nargs="*")
    p.set_defaults(run=cmd_merge)

    p = sub.add_parser("ui", help="serve the web UI and its API on 127.0.0.1")
    p.add_argument("--port", type=int, default=8741)  # 8765 is mediapause's
    p.add_argument("--no-open", action="store_true", help="do not open a browser")
    p.set_defaults(run=cmd_ui)
    return parser


def main(argv=None, repo=REPO):
    args = build_parser().parse_args(argv)
    # Once, here - not per record. `install` is the one command that legitimately
    # runs before the data repo is in place.
    if args.run not in (cmd_install, cmd_capture):
        steno.require_records(repo)
    try:
        return args.run(args, repo)
    except ImportError as exc:
        # The voice pass and review import these lazily (steno/speakers.py): one place to
        # say what to install, and a missing package never stops the catalog.
        if exc.name not in SPEAKER_PACKAGES:
            raise
        print(f"steno {args.command}: needs the speakers extra ({exc}).\n"
              "  uv sync --extra speakers      # in this directory",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
