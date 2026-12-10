"""git against the data repo: what a commit takes, and where sync looks for its state.

Real repos throughout; the one stand-in is `ssh`, a script first on PATH that runs the
peer's command here, as the peer would.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import steno  # noqa: E402
from steno import gitops  # noqa: E402
from test_sweep import build_repo  # noqa: E402


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def plain_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "t")
    git(path, "config", "user.email", "t@example.com")
    (path / "f").write_text("base\n")
    git(path, "add", "f")
    git(path, "commit", "-q", "-m", "base")
    return path


def test_a_commit_takes_only_its_own_paths(tmp_path):
    """Given another writer's file staged in the index, when steno commits its record,
    then the commit holds the record alone, returns its sha, and the other file is still
    staged; committing an unchanged path makes no commit and returns None.

    Falsifier: the foreign file in the commit, under steno's message.
    """
    repo = build_repo(tmp_path, [])
    (repo / "theirs.txt").write_text("not mine\n")
    git(repo, "add", "theirs.txt")
    mine = repo / "records" / "mine.json"
    mine.write_text("{}")
    sha = gitops.commit(repo, [mine], "mine")
    assert sha == git(repo, "rev-parse", "HEAD")
    assert git(repo, "show", "--name-only", "--format=", sha).split() == ["records/mine.json"]
    assert git(repo, "diff", "--cached", "--name-only") == "theirs.txt"
    assert gitops.commit(repo, mine, "again") is None


def test_merge_and_fetch_state_is_read_from_the_data_repo(tmp_path, monkeypatch):
    """Given STENO_DATA apart from the code directory, when the data repo is mid-merge or
    has fetched, then wedged and sync_health say so — they read the data repo's git dir,
    not <code>/.git.

    Falsifier: "never synced", or a mid-merge data repo reported healthy.
    """
    code = build_repo(tmp_path, [])
    data = plain_repo(tmp_path / "data")
    monkeypatch.setenv("STENO_DATA", str(data))
    git(data, "checkout", "-q", "-b", "side")
    (data / "g").write_text("side\n")
    git(data, "add", "g")
    git(data, "commit", "-q", "-m", "side")
    git(data, "checkout", "-q", "main")
    (data / "h").write_text("main\n")
    git(data, "add", "h")
    git(data, "commit", "-q", "-m", "main")
    git(data, "merge", "-q", "--no-commit", "--no-ff", "side")
    assert gitops.wedged(code), "MERGE_HEAD in the data repo"
    git(data, "merge", "--abort")
    assert not gitops.wedged(code)

    git(tmp_path, "clone", "-q", "--bare", str(data), str(tmp_path / "origin.git"))
    git(data, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(data, "fetch", "-q", "origin")
    assert gitops.sync_health(code).startswith("last 0m ago, 0 record(s) not yet sent")


def test_a_conflicting_pull_after_driving_the_peer_is_undone(tmp_path, monkeypatch):
    """Given the peer pushes a commit that conflicts with this machine's, when sync pulls
    it after driving the peer, then the merge is aborted and sync fails loudly — the repo
    is never left mid-merge for the daemon.

    Falsifier: exit 0 with MERGE_HEAD present (every later commit on this machine fails).
    """
    repo = build_repo(tmp_path / "mac", [])
    (repo / "f").write_text("base\n")
    git(repo, "add", "f")
    git(repo, "commit", "-q", "-m", "base")
    bare = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "fetch", "-q", "origin")
    peer = tmp_path / "peer"
    git(tmp_path, "clone", "-q", str(bare), str(peer))
    (repo / "f").write_text("mine\n")
    git(repo, "commit", "-q", "-am", "mine")

    config = repo / "config" / f"{steno.machine_id()}.json"
    conf = steno.load_config(repo)
    conf["sync_peer"] = {"host": "peer", "command": (
        f"cd '{peer}' && echo theirs > f && git -c user.name=p -c user.email=p@x "
        "commit -qam theirs && git push -qf origin main")}
    config.write_text(json.dumps(conf))
    git(repo, "commit", "-q", "-am", "config")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text('#!/bin/sh\nfor last; do :; done\nexec sh -c "$last"\n')
    (bin_dir / "ssh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    assert gitops.sync(repo) == 1
    assert not gitops.wedged(repo)
    assert git(repo, "status", "--porcelain") == ""
