#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy"]
# ///
"""sessions: keep recall's `sessions` store level with this machine's Claude Code and Codex chats.

  sessions sync [--store S] [--unit U] [--since YYYY-MM-DD]   mirror peers' chats, put new/changed
                                                              sessions, drop gone ones, pull peers' parts
  sessions turns FILE [--around T [--window K]]               the turns a session file yields, as JSON;
                                                              with --around, only K either side of turn T

Each machine indexes only the chats it hosted (into its own recall part); the other machine's
come with its part (`recall pull`). Its chat files are mirrored here too, read-only, under
~/.cache/recall/peers/<machine>/, so a hit's doc (a path under that machine's ~) can be read
around. A peer that can't be reached keeps its last mirror and copy: nothing drops.

The pusher for agent chats, as `steno embed` is for meetings: recall stays passive. One doc per
file (a subagent transcript is its own doc, meta.parent names its session), versioned by
mtime and size, newest first. What is embedded is what you remember a chat by: your prompts
and the assistant's prose. Tool calls and output, thinking, and text the harness injects
(reminders, skill bodies, AGENTS.md, command notices) stay out. Secrets go in as typed: the
same text already sits in the .jsonl files on this disk, and the database never leaves it.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import recall

HOME = Path.home()
CHATS = [".claude/projects", ".codex/sessions", ".codex/archived_sessions"]
MIRROR = HOME / ".cache/recall/peers"
ROOTS = [HOME / c for c in CHATS]
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
INJECTED = re.compile(r"\s*(<[a-zA-Z_-]+[ >]|# AGENTS\.md instructions|Base directory for this skill"
                      r"|This session is being continued|Caveat: The messages below)")


def _texts(content, kinds):
    if isinstance(content, str):
        return [content]
    return [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") in kinds]


def turns(path):
    """[{role, text, at}] from a Claude Code or Codex .jsonl, plus the session's meta."""
    out, meta = [], {}
    for line in open(path, encoding="utf-8", errors="replace"):
        try:
            d = json.loads(line)
        except ValueError:
            continue  # a live session's half-written last line
        if d.get("type") == "session_meta":  # Codex
            p = d.get("payload") or {}
            meta = {"tool": "codex", "session": p.get("id"), "cwd": p.get("cwd")}
            continue
        if d.get("type") == "response_item":  # Codex
            p = d.get("payload") or {}
            role, texts = p.get("role"), _texts(p.get("content"), ("input_text", "output_text"))
            if p.get("type") != "message" or role not in ("user", "assistant"):
                continue
        elif d.get("type") in ("user", "assistant"):  # Claude Code
            if not meta:
                meta = {"tool": "claude", "session": d.get("sessionId"), "cwd": d.get("cwd")}
                if d.get("isSidechain"):
                    meta["parent"] = meta.pop("session")
            if d.get("isMeta") or d.get("isCompactSummary"):
                continue
            role = d["type"]
            texts = _texts((d.get("message") or {}).get("content"), ("text",))
        else:
            continue
        for t in texts:
            t = REMINDER.sub("", t).strip()
            if t and not (role == "user" and INJECTED.match(t)):
                out.append({"role": role, "text": t, "at": d.get("timestamp")})
    meta["started"] = out[0]["at"] if out else None
    return out, meta


def _long(path):
    """Windows' extended-length form, so a subagent's chat deep under a scratch workspace (past
    260 characters) still opens; elsewhere the path itself."""
    return Path("\\\\?\\" + str(path.resolve())) if os.name == "nt" else path


def files(since=None):
    """{doc: (version, path)} for every session file, doc being the path under ~."""
    found = {}
    for root in map(_long, ROOTS):
        for f in root.glob("**/*.jsonl") if root.is_dir() else []:
            st = f.stat()
            if since and st.st_mtime < since:
                continue
            found[f.relative_to(_long(HOME)).as_posix()] = (f"{st.st_mtime_ns}:{st.st_size}", f)
    return found


def sync(store="sessions", unit=recall.UNIT, since=None):
    db = recall.connect()
    held = {d: json.loads(m).get("version") for d, m in
            db.execute("SELECT doc, meta FROM docs WHERE store = ?", (store,))}
    seen = files(since)
    stale = sorted((d for d, (v, _) in seen.items() if held.get(d) != v),
                   key=lambda d: seen[d][1].stat().st_mtime, reverse=True)  # newest first
    for i, d in enumerate(stale, 1):
        version, path = seen[d]
        ts, meta = turns(path)
        meta["machine"] = recall.MACHINE
        recall.put(db, store, {"doc": d, "meta": {**meta, "version": version}, "turns": ts}, unit=unit)
        if i % 100 == 0:
            print(f"sessions: {i}/{len(stale)}", file=sys.stderr, flush=True)
    gone = [] if since else sorted(held.keys() - seen.keys())  # --since sees a slice: drop nothing
    if gone:  # never an empty drop: that empties the store
        recall.drop(db, store, gone)
    recall.gc(db)
    return {"put": len(stale), "dropped": len(gone), "held": len(held)}


def pull(machine, peer):
    """Copy the peer's chats changed since the last pull into MIRROR/machine; False when unreachable.

    A day's slack before the last pull covers clock skew and time zones; tar keeps mtimes, so a
    re-copied file has the same version and re-embeds nothing. A peer's deleted chat stays here.
    """
    dest = MIRROR / machine
    dest.mkdir(parents=True, exist_ok=True)
    stamp, started = dest / ".pulled", time.time()
    newer = (f'--newer-mtime "{datetime.fromtimestamp(stamp.stat().st_mtime - 86400):%Y-%m-%d %H:%M:%S}" '
             if stamp.exists() else "")
    ssh = subprocess.Popen(["ssh", "-o", "ConnectTimeout=10", "-o", "BatchMode=yes", peer["ssh"],
                            f"tar -cf - -C {peer['home']} {newer}{' '.join(CHATS)}"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    subprocess.run(["tar", "-xf", "-", "-C", dest], stdin=ssh.stdout, stderr=subprocess.DEVNULL, check=False)
    ssh.stdout.close()
    if ssh.wait() == 255:  # ssh's own failure; tar's (a chat dir the peer lacks) still delivered the rest
        return False
    stamp.touch()
    os.utime(stamp, (started, started))
    return True


def on_battery():
    return sys.platform == "darwin" and "Battery Power" in subprocess.run(
        ["pmset", "-g", "batt"], capture_output=True, text=True).stdout


def main(argv=None):
    p = argparse.ArgumentParser(prog="sessions", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("sync")
    a.add_argument("--store", default="sessions")
    a.add_argument("--unit", choices=("message", "exchange", "window"), default=recall.UNIT)
    a.add_argument("--since", help="only files modified on or after this date (eval samples)")
    a.add_argument("--even-on-battery", action="store_true")
    a = sub.add_parser("turns")
    a.add_argument("file")
    a.add_argument("--around", type=int, metavar="T", help="a hit's chunk.turn: print only the turns near it")
    a.add_argument("--window", type=int, default=3, metavar="K", help="turns either side of --around (3)")
    args = p.parse_args(argv)
    if args.cmd == "turns":
        ts, meta = turns(args.file)
        if args.around is not None:  # each turn names its index, the one chunk.turn counts in
            ts = [{**t, "i": i} for i, t in enumerate(ts)][max(0, args.around - args.window):args.around + args.window + 1]
        print(json.dumps([ts, meta], indent=1))
        return
    if on_battery() and not args.even_on_battery:
        return
    with recall.trylock(HOME / ".cache/recall/sessions.lock") as held:
        if not held:
            print("sessions: already running")
            return
        peers = {m: peer for m, peer in recall.PEERS.items() if m != recall.MACHINE}
        if not peers:
            print(f"sessions: no peers to mirror: set \"peers\" in {recall.CONFIG} (see config.example.json)", file=sys.stderr)
        for machine, peer in peers.items():
            if not pull(machine, peer):
                print(f"sessions: {machine} unreachable, keeping its last mirror", file=sys.stderr)
        since = datetime.fromisoformat(args.since).timestamp() if args.since else None
        print(json.dumps(sync(args.store, args.unit, since)))
        if not since:
            with recall.trylock(recall.home() / "pull.lock") as pulling:
                for machine in peers if pulling else []:
                    recall.pull(machine)


if __name__ == "__main__":
    main()
