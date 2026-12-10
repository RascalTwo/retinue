"""The production shape: the catalog in its own git repo (STENO_DATA), apart from the
code directory, which retinue versions and the daemon runs from.

Every other test keeps the two in one directory (conftest drops STENO_DATA), which is how
ignore writes 500'd in production while the suite stayed green: a file in the code dir
cannot be committed to the data repo. Here each write that commits runs against two
repos, and both must be clean afterwards.
"""

import glob
import json
import shutil
import time
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import steno  # noqa: E402
from steno.api import create_app  # noqa: E402
from stenocli import cli  # noqa: E402
from test_api import OWN  # noqa: E402
from test_speakers import FakeExtractor  # noqa: E402
from test_sweep import build_repo, make_playable  # noqa: E402

ME = steno.machine_id()
LEGACY = "**/legacy/**"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def clean(repo):
    return git(repo, "status", "--porcelain") == ""


@pytest.fixture
def split(tmp_path, monkeypatch):
    """A code dir (config, scratch, the real .gitignore, and a legacy .stenoignore it
    has always held) and a separate data repo holding records/, one recording swept."""
    media = tmp_path / "media"
    (media / "legacy").mkdir(parents=True)
    code = build_repo(tmp_path, [media])
    shutil.copy(HERE.parent / ".gitignore", code / ".gitignore")
    (code / steno.IGNORE_FILE).write_text(f"# the live one's shape\n{LEGACY}\n")
    git(code, "add", "-A")
    git(code, "commit", "-q", "-m", "code")
    data = tmp_path / "data"
    (data / "records").mkdir(parents=True)
    (data / "records" / ".gitkeep").write_text("")
    git(tmp_path, "init", "-q", "-b", "main", str(data))
    for key, value in (("user.name", "steno test"), ("user.email", "test@example.com")):
        git(data, "config", key, value)
    git(data, "add", "-A")
    git(data, "commit", "-q", "-m", "data")
    monkeypatch.setenv("STENO_DATA", str(data))
    make_playable(media / "a.mp4")
    make_playable(media / "legacy" / "old.mp4")
    assert steno.sweep(code) == 1, "the legacy pattern still keeps legacy/ out"
    return code, data, media


def test_ignores_are_committed_to_the_data_repo_and_the_legacy_file_still_counts(split,
                                                                                capsys):
    """GIVEN the code dir's legacy .stenoignore, and a separate data repo
    WHEN patterns and a sha are ignored from the CLI and the page, and a record's path
    THEN each lands in the data repo's own ignore file, one commit each
    THEN the legacy file is byte for byte as it was, and both repos are clean
    THEN the page lists legacy and new patterns alike, and the sweep honours both"""
    code, data, media = split
    legacy = (code / steno.IGNORE_FILE).read_bytes()
    api = TestClient(create_app(code), base_url="http://127.0.0.1")
    sha = "ab" * 32
    assert cli.main(["ignore", "**/cli/**"], code) == 0
    assert cli.main(["ignore-sha", sha], code) == 0
    assert api.post("/api/ignore", headers=OWN, json={"pattern": "**/page/**"}).status_code == 200
    rel = steno.paths.relpath_of(code, steno.record_path(code, ME, media / "a.mp4"))
    assert api.post("/api/ignore/record", headers=OWN, json={"record": rel}).status_code == 200
    assert api.post("/api/ignore", headers=OWN,
                    json={"pattern": LEGACY}).json()["added"] is False

    assert git(data, "log", "--format=%s", "-4").splitlines()[0].startswith("ignore: ")
    assert (data / steno.IGNORE_SHA_FILE).read_text().split() == [sha]
    assert (code / steno.IGNORE_FILE).read_bytes() == legacy
    assert clean(code) and clean(data), (git(code, "status", "--porcelain"),
                                         git(data, "status", "--porcelain"))
    listed = api.get("/api/ignore").json()
    assert listed["patterns"][:3] == ["**/cli/**", "**/page/**",
                                      glob.escape(str(media / "a.mp4"))]
    assert listed["patterns"][3:] == [LEGACY] and listed["shas"] == [sha]
    (media / "page").mkdir()
    make_playable(media / "page" / "b.mp4")
    assert steno.sweep(code) == 0


def test_the_writes_a_person_makes_leave_both_repos_clean(split, monkeypatch):
    """GIVEN the code dir and a separate data repo
    WHEN the page groups the record's voices, drops the record, and (once swept again)
    deletes the media
    THEN each lands in the data repo, and after each both repos are clean"""
    from steno import voices
    monkeypatch.setattr(voices, "diarize", lambda wav, config: [(0.0, 999.0, "0")])
    code, data, media = split
    api = TestClient(create_app(code, extractor=lambda: FakeExtractor([1.0, 0.0, 0.0])),
                     base_url="http://127.0.0.1")
    rel = steno.paths.relpath_of(code, steno.record_path(code, ME, media / "a.mp4"))

    def done(job):
        while (now := api.get("/api/job").json())["state"] == "running":
            time.sleep(0.05)
        assert now["id"] == job["id"] and now["state"] == "done", now

    done(api.post("/api/voices", headers=OWN, json={"record": rel}).json())
    assert clean(code) and clean(data)
    assert api.post("/api/drop", headers=OWN, json={"record": rel}).status_code == 200
    assert git(data, "log", "-1", "--format=%s") == "drop: a.mp4.json"
    assert clean(code) and clean(data)
    assert steno.sweep(code) == 1
    got = api.post("/api/delete", headers=OWN, json={"record": rel, "confirm": "a.mp4"})
    assert got.status_code == 200, got.text
    assert clean(code) and clean(data)
    assert json.loads(git(data, "show", f"HEAD:records/{rel}"))["text"]


def test_both_machines_ignoring_at_once_merge_instead_of_wedging_sync(split, monkeypatch):
    """GIVEN two clones of the data repo (the two machines), neither with an ignore file yet
    WHEN each ignores a different pattern and syncs
    THEN sync succeeds on both, nothing is left unmerged
    THEN the second machine's ignore file holds both patterns"""
    code, data, _ = split
    bare = data.parent / "bare.git"
    git(data.parent, "clone", "-q", "--bare", str(data), str(bare))
    machines = []
    for name in ("mac", "pc"):
        clone = data.parent / name
        git(data.parent, "clone", "-q", str(bare), str(clone))
        for key, value in (("user.name", name), ("user.email", f"{name}@example.com")):
            git(clone, "config", key, value)
        machines.append(clone)
    for clone, pattern in zip(machines, ("**/from-mac/**", "**/from-pc/**")):
        monkeypatch.setenv("STENO_DATA", str(clone))
        assert steno.ignore_pattern(code, pattern)
    for clone in machines:
        monkeypatch.setenv("STENO_DATA", str(clone))
        assert steno.sync(code) == 0
        assert not steno.wedged(code)
    assert sorted((machines[1] / steno.IGNORE_FILE).read_text().split()) == [
        "**/from-mac/**", "**/from-pc/**"]
