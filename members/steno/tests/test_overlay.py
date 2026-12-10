"""Two machines, one catalog: human decisions and voice profiles never make one machine
write a file the other owns (docs/DESIGN.md#identity).

Real git end to end: a bare repo and two clones. Clone A is this machine and runs steno;
clone B is "the PC", whose own writes (a speaker pass re-run, its own enrolment) are
made the way its sweep makes them — edit its own files, commit, push.
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import steno  # noqa: E402
from steno import browse, labels, review, speakers  # noqa: E402
from test_sweep import build_repo  # noqa: E402

PC = "desktop-pc"


def git(repo, *args, check=True):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert not check or done.returncode == 0, done.stderr
    return done


def two_machines(tmp_path):
    """(this machine's repo, the PC's clone), both tracking one bare origin."""
    mac = build_repo(tmp_path / "mac", [])
    bare = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(mac), str(bare))
    git(mac, "remote", "add", "origin", str(bare))
    git(mac, "fetch", "-q", "origin")
    git(mac, "branch", "-q", "--set-upstream-to=origin/main")
    pc = tmp_path / "pc"
    git(tmp_path, "clone", "-q", str(bare), str(pc))
    for key, value in (("user.name", "pc"), ("user.email", "pc@example.com")):
        git(pc, "config", key, value)
    return mac, pc


def sync(repo):
    """What `steno sync` does, minus the peer: pull (merge), then push."""
    pulled = git(repo, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main", check=False)
    assert pulled.returncode == 0, f"pull conflicted: {pulled.stdout}{pulled.stderr}"
    git(repo, "push", "-q", "origin", "main")


def pc_commits(pc, path, data, message):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")
    git(pc, "add", "-A")
    git(pc, "commit", "-q", "-m", message)


SEGS = [{"start": 0, "end": 3, "text": " hello", "voice_group": "V1"},
        {"start": 3, "end": 6, "text": " there", "voice_group": "V2"}]


def enrol(repo, name, recording):
    """What a review commit adds: this machine's profile file with one voiceprint."""
    speakers.save_profile(repo, speakers.add_voiceprints(
        speakers.own_profile(repo, name), [[1.0, 0.0]], {"recording": recording, "spans": [(0, 3)]},
        "mix"))


def test_reviewing_a_pc_meeting_on_the_mac_writes_only_the_macs_files(tmp_path, monkeypatch):
    """Given a record the PC owns, when the Mac reviews a line of it and commits, then the
    commit touches only the Mac's overlay; every reader on both machines shows the human
    label; and the PC regrouping the same record meanwhile still syncs cleanly.

    Falsifier: the Mac's commit naming the PC's record — which is what made both machines'
    syncs wedge on a conflict inside one-line JSON.
    """
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "sessions"))
    mac, pc = two_machines(tmp_path)
    rel = f"{PC}/G/rec/call.mkv.json"
    record = {"text": "", "media": "present", "segments": SEGS, "voice_pass": {"groups": 2}}
    pc_commits(pc, pc / "records" / rel, record, "pc: sweep")
    git(pc, "push", "-q", "origin", "main")
    sync(mac)
    on_mac = steno.records_dir(mac) / rel
    before = on_mac.read_bytes()

    review.act(mac, f"{rel}#0", "rename", "Moe, Max", new=True)
    out = review.commit(mac, extractor=lambda: (_ for _ in ()).throw(SystemExit("no")))
    assert out["commit"] and out["counts"]["rename"] == 1
    changed = git(mac, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert changed == [f"labels/{steno.machine_id()}.json"]
    assert on_mac.read_bytes() == before

    assert steno.render(mac, on_mac) == ("ready", "[Moe, Max] hello\nthere\n")
    shown = browse.transcript(mac, rel)
    assert shown and shown["lines"][0]["speaker"]["name"] == "Moe, Max"

    # the PC regroups the same record meanwhile, then both sync
    pc_commits(pc, pc / "records" / rel, {**record, "segments": [
        SEGS[0], {**SEGS[1], "voice_group": "V1"}]}, "pc: voices again")
    sync(mac)
    sync(pc)
    sync(mac)
    seen_on_pc = labels.read_record(pc, pc / "records" / rel)["segments"]
    assert seen_on_pc[0]["speaker"]["name"] == "Moe, Max"
    assert seen_on_pc[1]["voice_group"] == "V1", "the PC's own work kept"


def test_both_machines_enrol_one_person_and_rename_them_without_conflict(tmp_path):
    """Given the Mac and the PC each enrolling Doe, Jane, when both sync, then there is no
    conflict and the library holds both machines' voiceprints; when the Mac renames her, the
    PC's file is untouched yet the library shows one person under the new name, with the
    old as an alias.

    Falsifier: one shared profiles/doe-jane.json that both machines rewrite.
    """
    mac, pc = two_machines(tmp_path)
    enrol(mac, "Doe, Jane", "mac.mkv")
    git(mac, "add", "-A")
    git(mac, "commit", "-q", "-m", "mac enrols")
    theirs = {"name": "Doe, Jane", "aliases": [], "voiceprints": [
        {"vec": [0.0, 1.0], "from": {"recording": "pc.mkv", "start": 5, "end": 9}}]}
    pc_file = pc / "profiles" / "doe-jane" / f"{PC}.json"
    pc_commits(pc, pc_file, theirs, "pc enrols")
    pc_commits(pc, pc / "profiles" / "roe-rick" / f"{PC}.json",
               {"name": "Roe, Rick", "aliases": [], "voiceprints": [{"vec": [1.0, 1.0]}]},
               "pc enrols another")
    git(pc, "push", "-q", "origin", "main")
    sync(mac)
    sync(pc)

    library = speakers.load_profiles(mac)
    assert sorted(library) == ["doe-jane", "roe-rick"]
    assert sorted(v["from"]["recording"] for v in library["doe-jane"]["voiceprints"]) == [
        "mac.mkv", "pc.mkv"]

    pc_bytes = (steno.data_root(mac) / "profiles" / "doe-jane" / f"{PC}.json").read_bytes()
    assert speakers.rename(mac, "Doe, Jane", "Doe, Janet")["profiles"] == 1
    assert (steno.data_root(mac) / "profiles" / "doe-jane" / f"{PC}.json").read_bytes() \
        == pc_bytes, "the PC's file is the PC's"
    library = speakers.load_profiles(mac)
    assert sorted(library) == ["doe-janet", "roe-rick"]
    assert library["doe-janet"]["name"] == "Doe, Janet"
    assert library["doe-janet"]["aliases"] == ["Doe, Jane"]
    assert len(library["doe-janet"]["voiceprints"]) == 2


def _moved_recording(tmp_path):
    """A swept recording, then moved on disk and swept again: adopted at the new path, the
    old record absent and not yet consolidated. (repo, old rel, new rel)."""
    import shutil

    from test_sweep import make_playable
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    make_playable(media / "original.mp4")
    assert steno.sweep(repo) == 1
    old = steno.record_path(repo, steno.machine_id(), media / "original.mp4")
    (media / "elsewhere").mkdir()
    shutil.move(str(media / "original.mp4"), str(media / "elsewhere" / "moved.mp4"))
    new = steno.record_path(repo, steno.machine_id(), media / "elsewhere" / "moved.mp4")
    return repo, old, new


def rel_of(repo, record):
    return steno.paths.relpath_of(repo, record)


def test_a_decision_follows_its_recording_when_it_moves(tmp_path):
    """Given this machine's human label on a recording, made after the move was adopted
    but before the old record consolidated, when the next sweep deletes the old record,
    then the label is on the recording's new record and nothing in the overlay still
    names the deleted one; the move committed the overlay with it.

    Falsifier: the decision keyed to a record that no longer exists, so no reader ever
    shows it again.
    """
    repo, old, new = _moved_recording(tmp_path)
    steno.sweep(repo)                                  # adopts at the new path
    assert new.exists() and old.exists()
    review.act(repo, f"{rel_of(repo, old)}#0", "rename", "Moe, Max", new=True)
    review.commit(repo, extractor=lambda: (_ for _ in ()).throw(SystemExit("no model")))

    steno.sweep(repo)                                  # consolidates: the old one goes
    assert not old.exists()
    assert labels.read_record(repo, new)["segments"][0]["speaker"]["name"] == "Moe, Max"
    keys = labels.read(repo)["labels"]
    assert not any(k.startswith(rel_of(repo, old) + "#") for k in keys)
    assert git(repo, "status", "--porcelain", "--", "labels", "records").stdout == ""


def test_another_machines_decision_follows_a_recording_this_machine_moves(tmp_path):
    """Given the PC's human label (in the PC's overlay) on this machine's recording, when
    the recording moves here and is adopted and consolidated, then the new record shows the
    PC's label though the PC's overlay still names the old record.

    Falsifier: an adopted record holding only the raw transcript, the PC's decision lost.
    """
    repo, old, new = _moved_recording(tmp_path)
    seg = json.loads(old.read_text(encoding="utf-8"))["segments"][0]
    decided = {"name": "Poe, Pat", "source": "human", "score": None}
    (steno.data_root(repo) / "labels").mkdir(exist_ok=True)
    labels.path(repo, PC).write_text(labels.dumps({"labels": {
        f"{rel_of(repo, old)}#0": labels.entry(seg, decided, 1.0)}, "aliases": {}}))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the PC's review, synced")

    steno.sweep(repo)                                  # adopts
    steno.sweep(repo)                                  # consolidates
    assert not old.exists()
    assert labels.read_record(repo, new)["segments"][0]["speaker"]["name"] == "Poe, Pat"


def test_renaming_a_person_commits_the_overlay_and_the_moved_profile(tmp_path):
    """Given this machine's committed profile for Doe, Jane, when `people-rename` renames
    her, then one commit holds the new alias, the profile under the new name and the old
    profile's deletion, and nothing is left uncommitted.

    Falsifier: the rename sitting in the working tree, where the next sweep commits it
    under its own message or a `git checkout` silently undoes it.
    """
    from stenocli import cli
    repo = build_repo(tmp_path, [])
    enrol(repo, "Doe, Jane", "mac.mkv")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "enrolled")
    me = steno.machine_id()

    assert cli.main(["people-rename", "Doe, Jane", "Doe, Janet", "--new-person"], repo) == 0
    assert git(repo, "status", "--porcelain", "--", "labels", "profiles").stdout == ""
    shown = git(repo, "show", "--name-status", "--format=", "HEAD").stdout.split("\n")
    assert sorted(filter(None, shown)) == [f"A\tlabels/{me}.json",
                                           f"A\tprofiles/doe-janet/{me}.json",
                                           f"D\tprofiles/doe-jane/{me}.json"]
