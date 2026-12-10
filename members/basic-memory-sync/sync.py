"""Offline-first Git sync for Basic Memory Markdown libraries."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path


def git(repo, *args, check=True):
    done = subprocess.run(["git", "-C", str(repo), *map(str, args)],
                          capture_output=True, text=True, timeout=180, check=False)
    if check and done.returncode:
        raise RuntimeError(done.stderr.strip() or done.stdout.strip())
    return done


def log(config, message):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
    path = Path(config["log"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(line + "\n")


def stable_commit(repo, message):
    """Commit a stable snapshot; leave any concurrently changing file uncommitted."""
    git(repo, "add", "-A")
    staged = git(repo, "diff", "--cached", "--name-only", "-z").stdout.split("\0")
    for name in filter(None, staged):
        path = Path(repo, name)
        indexed = git(repo, "rev-parse", f":{name}", check=False)
        if path.is_file():
            working = git(repo, "hash-object", "--", name).stdout.strip()
            if indexed.returncode or working != indexed.stdout.strip():
                raise RuntimeError(f"{name} changed while Git was staging; retry next cycle")
        elif indexed.returncode == 0:
            raise RuntimeError(f"{name} changed while Git was staging; retry next cycle")
    if git(repo, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return None
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def descendant(repo, older, newer):
    return git(repo, "merge-base", "--is-ancestor", older, newer,
               check=False).returncode == 0


@contextmanager
def coordinator_lock(path):
    """A process-wide OS lock; the kernel releases it if the task is killed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def client_cycle(config):
    repo, remote = Path(config["repo"]), config.get("remote", "origin")
    device, branch = config["device"], config["device"]
    git(repo, "switch", branch)
    stable_commit(repo, f"memory update ({device})")
    try:
        git(repo, "push", remote, f"HEAD:refs/heads/{branch}")
        git(repo, "fetch", remote, "main", branch)
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        log(config, f"peer unavailable or push deferred; local commits retained: {error}")
        return 0
    local, published = "HEAD", f"refs/remotes/{remote}/main"
    if descendant(repo, local, published):
        git(repo, "merge", "--ff-only", published)
        # Publish the fast-forward so the coordinator sees one monotonically growing
        # branch per device. Never force-update or discard an offline commit.
        git(repo, "push", remote, f"HEAD:refs/heads/{branch}")
    log(config, "client cycle complete")
    return 0


def conflict_sides(text):
    """Return ours/theirs sections from Git's default (non-diff3) conflict format."""
    lines = text.splitlines(keepends=True)
    conflicts = []
    i = 0
    while i < len(lines):
        if not lines[i].startswith("<<<<<<< "):
            i += 1
            continue
        i += 1
        ours = []
        while i < len(lines) and lines[i].rstrip("\r\n") != "=======":
            ours.append(lines[i])
            i += 1
        if i == len(lines):
            raise ValueError("malformed Git conflict: missing separator")
        i += 1
        theirs = []
        while i < len(lines) and not lines[i].startswith(">>>>>>> "):
            theirs.append(lines[i])
            i += 1
        if i == len(lines):
            raise ValueError("malformed Git conflict: missing end marker")
        i += 1
        conflicts.append(("".join(ours), "".join(theirs)))
    if not conflicts:
        raise ValueError("unmerged file has no standard Git conflict markers")
    return conflicts


def model_merge(config, path, ours, theirs, ours_label, theirs_label):
    endpoint = config.get("ollama_url", "http://127.0.0.1:11434/api/chat")
    model = config.get("model", "qwen3.5:9b")
    prompt = (
        "Merge these two conflicting Basic Memory Markdown versions. Keep all compatible "
        "material, and put BOTH conflicting versions verbatim under a heading containing "
        "'Needs review'. Return JSON only as {\"merged_markdown\": string}. Do not omit "
        "or paraphrase either version. Preserve all claims.\n\n"
        f"Path: {path}\n\n{ours_label.upper()} VERSION:\n{ours}\n\n"
        f"{theirs_label.upper()} VERSION:\n{theirs}"
    )
    body = json.dumps({"model": model, "stream": False, "format": "json",
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    request = urllib.request.Request(endpoint, data=body,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=240) as response:
        raw = json.loads(response.read())
    result = json.loads(raw["message"]["content"])["merged_markdown"]
    if not isinstance(result, str):
        raise TypeError("model result is not Markdown text")
    marker = re.search(r"^#{1,6}\s+needs[- ]review\b.*$", result,
                       re.IGNORECASE | re.MULTILINE)
    if not marker:
        raise ValueError("model omitted the needs-review marker")
    review = result[marker.start():]
    for source in (ours, theirs):
        if not source.strip() or source.strip() not in review:
            raise ValueError("model omitted or altered a conflicting version")
    return result


def safe_merge(config, path, content, ours_label="current main", theirs_label="incoming"):
    conflicts = conflict_sides(content)
    sections = []
    for index, (ours, theirs) in enumerate(conflicts, 1):
        try:
            sections.append(model_merge(config, path, ours, theirs, ours_label, theirs_label))
        except (OSError, TimeoutError, TypeError, ValueError, KeyError, json.JSONDecodeError,
                urllib.error.URLError) as error:
            log(config, f"model could not safely merge {path} hunk {index}: {error}")
            # A deterministic fallback keeps both exact alternatives visible to Basic
            # Memory and makes the remaining human decision explicit.
            ours_text = ours or "[This side deleted the conflicting text.]\n"
            theirs_text = theirs or "[This side deleted the conflicting text.]\n"
            sections.append("## Needs review\n\n### " + ours_label.title() +
                            " version\n\n" + ours_text + "\n### " +
                            theirs_label.title() + " version\n\n" + theirs_text)
    # Replace conflict hunks in order while preserving the common portions.
    lines = content.splitlines(keepends=True)
    out, i, index = [], 0, 0
    while i < len(lines):
        if not lines[i].startswith("<<<<<<< "):
            out.append(lines[i])
            i += 1
            continue
        i += 1
        while i < len(lines) and lines[i].rstrip("\r\n") != "=======":
            i += 1
        i += 1
        while i < len(lines) and not lines[i].startswith(">>>>>>> "):
            i += 1
        i += 1
        out.append(sections[index].rstrip() + "\n")
        index += 1
    merged = "".join(out)
    if re.search(r"^(?:<{7}|={7}|>{7}).*$", merged, re.MULTILINE):
        raise ValueError("conflict markers remain after resolution")
    return merged


def coordinator_cycle(config):
    repo = Path(config.get("coordinator_repo", config["repo"]))
    lock_path = config.get("lock", repo.parent / ".basic-memory-coordinator.lock")
    with coordinator_lock(lock_path) as acquired:
        if not acquired:
            log(config, "coordinator already running; this cycle waits for the next tick")
            return 0
        return _coordinator_cycle_locked(config)


def _coordinator_cycle_locked(config):
    repo = Path(config.get("coordinator_repo", config["repo"]))
    remote = config.get("remote", "origin")
    git(repo, "fetch", remote, "pc", "mac", "main")
    before = git(repo, "rev-parse", "HEAD").stdout.strip()
    staging = Path(config.get("staging", Path(tempfile.gettempdir()) / "basic-memory-merge"))
    if staging.exists():
        git(repo, "worktree", "remove", "--force", staging, check=False)
    git(repo, "worktree", "prune")
    git(repo, "worktree", "add", "--detach", staging, before)
    try:
        for branch in ("pc", "mac"):
            source = f"refs/remotes/{remote}/{branch}"
            current = git(staging, "rev-parse", "HEAD").stdout.strip()
            if descendant(staging, source, current):
                continue
            result = git(staging, "-c", "merge.conflictStyle=merge", "merge",
                         "--no-commit", "--no-ff", source, check=False)
            if result.returncode:
                paths = git(staging, "diff", "--name-only", "--diff-filter=U", "-z").stdout.split("\0")
                if not paths or any(not name.lower().endswith(".md") for name in filter(None, paths)):
                    raise RuntimeError("non-Markdown or unrecognized merge conflict; source commits retained")
                for name in filter(None, paths):
                    file = Path(staging, name)
                    file.write_text(safe_merge(config, name, file.read_text(encoding="utf-8"),
                                               "main", branch),
                                    encoding="utf-8")
                    git(staging, "add", "--", name)
            if git(staging, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode == 0:
                git(staging, "commit", "-m", f"reconcile {branch} memory edits")
        after = git(staging, "rev-parse", "HEAD").stdout.strip()
        if after != before:
            # The coordinator clone is not a live Basic Memory library. Advancing its
            # main branch and publishing is safe; the client folders fast-forward later.
            git(repo, "merge", "--ff-only", after)
            git(repo, "push", remote, "HEAD:refs/heads/main")
        log(config, "coordinator cycle complete")
        return 0
    finally:
        git(repo, "worktree", "remove", "--force", staging, check=False)
        git(repo, "worktree", "prune", check=False)


def load_config(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        return json.load(stream)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--mode", choices=("client", "coordinator", "pc-cycle"), required=True)
    args = parser.parse_args()
    config = load_config(args.config)
    try:
        if args.mode in ("client", "pc-cycle"):
            client_cycle(config)
        if args.mode in ("coordinator", "pc-cycle"):
            coordinator_cycle(config)
        return 0
    except Exception as error:  # noqa: BLE001 - CLI boundary must log all failed cycles.
        log(config, f"ERROR: {error}")
        print(f"basic-memory-sync: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
