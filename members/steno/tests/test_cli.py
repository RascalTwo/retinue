"""The CLI surface: every read command's --json carries the data its text shows, and
the commands that are now thin wrappers over library functions still do their job.

Real temp repos, real git, real ffprobe; the only fake is transcribe-media (see
test_sweep.build_repo). Commands run through `main(argv, repo)`, argument parsing
included, with pytest's capsys reading what was printed.
"""

import datetime
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import steno  # noqa: E402
from stenocli import cli  # noqa: E402
from test_sweep import build_repo, make_playable  # noqa: E402


def run(repo, capsys, *argv):
    """Run one CLI command; return (exit code, stdout, stderr)."""
    code = cli.main(list(argv), repo)
    out = capsys.readouterr()
    return code, out.out, out.err


def run_json(repo, capsys, *argv):
    code, out, _ = run(repo, capsys, *argv, "--json")
    assert code == 0
    return json.loads(out)


def write_record(repo, relpath, **fields):
    path = steno.records_dir(repo) / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"text": "", "segments": [], **fields}), encoding="utf-8")
    return path


def test_status_json_carries_what_the_text_shows(swept, capsys):
    """GIVEN one recording transcribed and one queued
    WHEN status is printed as JSON and as text
    THEN the JSON counts the record, the queue, each stage's gear and the last sweep
    THEN the text shows the same numbers"""
    repo, _ = swept
    data = run_json(repo, capsys, "status")
    assert data["machine"] == steno.machine_id()
    assert (data["records"], data["queued"], data["failed"]) == (1, 1, [])
    assert [s["gear"] for s in data["stages"]] == ["turbo"] * 4 and data["last_sweep"]

    _, text, _ = run(repo, capsys, "status")
    assert f"records    {data['records']}  (0 with media absent)" in text
    assert f"queued     {data['queued']} not yet transcribed" in text
    assert "gears      transcribe           turbo" in text
    assert f"sync       {data['sync']}" in text


def test_progress_json_lists_this_machine_live_then_the_others(swept, capsys):
    """GIVEN another machine's published progress
    WHEN progress is printed
    THEN this machine comes first, live
    THEN the other follows as published, with when
    THEN the text totals both"""
    repo, _ = swept
    published = steno.publish_progress(repo, "the-other-machine", 400, 6600)
    steno.commit(repo, [published], "progress: the-other-machine")
    rows = run_json(repo, capsys, "progress")
    as_of = rows[1].pop("as_of")
    assert rows == [
        {"machine": steno.machine_id(), "done": 1, "queued": 1, "live": True, "as_of": None},
        {"machine": "the-other-machine", "done": 400, "queued": 6600, "live": False},
    ]
    assert abs(datetime.datetime.fromisoformat(as_of).timestamp() - time.time()) < 60
    _, text, _ = run(repo, capsys, "progress")
    assert "401 of 7,002 recordings" in text and "6,601 still to transcribe" in text
    assert f"(as of {as_of})" in text


def test_status_names_the_queue_head_the_file_in_hand_and_the_pace(tmp_path, capsys):
    """GIVEN a transcriber that snapshots steno's state and takes at least 0.3 s a file
    WHEN a sweep takes three of four files
    THEN each file showed as processing while it ran
    THEN nothing is processing after
    THEN the pace is the median of three real timings, so at least 0.3 s
    THEN the queue head is the fourth file"""
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    for seconds, name in enumerate("abcd", start=1):   # distinct bytes: no adoption
        make_playable(media / f"{name}.mp4", seconds=seconds)
    config_path = repo / "config" / f"{steno.machine_id()}.json"
    config = json.loads(config_path.read_text())
    spy = tmp_path / "spy.py"
    spy.write_text(
        "import json, subprocess, sys, time\n"
        "time.sleep(0.3)\n"
        f"state = json.load(open({str(repo / steno.STATE_FILE)!r}))\n"
        f"open({str(tmp_path / 'seen')!r}, 'a').write(state['processing']['path'] + '\\n')\n"
        f"sys.exit(subprocess.run([sys.executable, {config['transcribe_media'][1]!r}]"
        " + sys.argv[1:]).returncode)\n")
    config["transcribe_media"] = [sys.executable, str(spy)]
    config_path.write_text(json.dumps(config))

    assert steno.sweep(repo, limit=3) == 3
    seen = (tmp_path / "seen").read_text().split()
    assert seen == [str(media / f"{n}.mp4") for n in "abc"]

    data = run_json(repo, capsys, "status")
    assert data["processing"] is None
    assert data["next"] == [str(media / "d.mp4")]
    assert data["pace"]["files"] == 3 and data["pace"]["seconds_per_file"] >= 0.3
    _, text, _ = run(repo, capsys, "status")
    assert "next: d.mp4" in text and "(median of the last 3)" in text


def test_a_sweep_clears_a_processing_mark_left_by_one_that_died(swept, capsys):
    """GIVEN a processing mark left by a sweep that died
    WHEN status runs
    THEN it shows the file as in hand
    WHEN the next sweep starts
    THEN the mark is gone"""
    repo, media = swept
    state = steno.load_state(repo)
    state["processing"] = {"path": str(media / "b.mp4"), "since": 1.0}
    steno.save_state(state, repo)
    assert run_json(repo, capsys, "status")["processing"]["since"] == 1.0
    assert "now        b.mp4" in run(repo, capsys, "status")[1]
    steno.sweep(repo, limit=0)
    assert run_json(repo, capsys, "status")["processing"] is None


def test_recent_json_is_newest_first_and_honours_the_limit(swept, capsys):
    """GIVEN two transcribed recordings
    WHEN recent is printed
    THEN -n limits the rows
    THEN rows are newest first, each naming a record that exists
    THEN the text ends with the newest media path"""
    repo, _ = swept
    assert steno.sweep(repo) == 1
    rows = run_json(repo, capsys, "recent", "-n", "1")
    assert len(rows) == 1
    everything = run_json(repo, capsys, "recent")
    assert [r["recorded_at"] for r in everything] == sorted(
        (r["recorded_at"] for r in everything), reverse=True)
    assert {Path(r["media"]).name for r in everything} == {"a.mp4", "b.mp4"}
    assert all(Path(r["record"]).is_file() for r in everything)

    _, text, _ = run(repo, capsys, "recent", "-n", "1")
    assert text.strip().endswith(rows[0]["media"])


def test_recent_on_an_empty_machine_says_so_on_stderr(tmp_path, capsys):
    """GIVEN no records
    WHEN recent runs
    THEN stdout is empty and stderr says why
    THEN --json is an empty list"""
    repo = build_repo(tmp_path, [])
    code, out, err = run(repo, capsys, "recent")
    assert (code, out) == (0, "") and "no recordings transcribed" in err
    assert run_json(repo, capsys, "recent") == []


def test_absent_and_duplicates_json(tmp_path, capsys):
    """GIVEN an absent record whose content is present on another machine, and a unique one
    WHEN absent and duplicates are printed
    THEN absent lists the one with its size
    THEN duplicates lists the shared hash as a move still to consolidate
    THEN the text says the same"""
    repo = build_repo(tmp_path, [])
    write_record(repo, "mac/x.mkv.json", text="twelve chars", sha256="aa", media="absent")
    write_record(repo, "pc/G/x.mkv.json", sha256="aa", media="present")
    write_record(repo, "pc/G/y.mkv.json", sha256="bb", media="present")

    assert run_json(repo, capsys, "absent") == [{"record": "mac/x.mkv.json", "chars": 12}]
    assert run_json(repo, capsys, "duplicates") == [{
        "sha256": "aa", "pending_move": True,
        "records": [{"record": "mac/x.mkv.json", "media": "absent"},
                    {"record": "pc/G/x.mkv.json", "media": "present"}]}]

    _, text, _ = run(repo, capsys, "duplicates")
    assert "aa   (a move still to consolidate)" in text and "[absent] mac/x.mkv.json" in text
    _, text, _ = run(repo, capsys, "absent")
    assert "12 chars  mac/x.mkv.json" in text and "1 record(s) with no media" in text


def test_nothing_absent_or_duplicated_is_said_plainly(tmp_path, capsys):
    """GIVEN an empty catalog
    WHEN absent and duplicates run
    THEN each says so in words"""
    repo = build_repo(tmp_path, [])
    assert run(repo, capsys, "absent")[1] == "nothing is absent\n"
    assert run(repo, capsys, "duplicates")[1] == "no content is duplicated\n"


def test_log_json_and_text_agree_with_git(swept, capsys):
    """GIVEN catalog commits, one by a machine with a long name
    WHEN log is printed
    THEN the JSON lists them newest first with the full machine name
    THEN the text is byte-identical to git's own rendering"""
    repo, _ = swept
    # A machine name longer than the 16-column author field, committed as an event.
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=a-machine-name-past-16",
                    "commit", "-q", "--allow-empty", "-m", "lost: gone.mp4"], check=True)
    events = run_json(repo, capsys, "log")
    assert [e["subject"] for e in events] == ["lost: gone.mp4", "transcribe: a.mp4"]
    assert events[0]["machine"] == "a-machine-name-past-16"

    # The text form must stay byte-identical to what git itself renders.
    git_says = subprocess.run(
        ["git", "-C", str(repo), "log", "-E",
         "--grep=^(transcribe|adopt|moved|lost|found|drop|reindex|ignore):",
         "--date=format:%m-%d %H:%M", "--format=%ad  %<(16,trunc)%an%s"],
        capture_output=True, text=True, check=True).stdout
    assert run(repo, capsys, "log")[1] == git_says
    assert run_json(repo, capsys, "log", "-n", "1") == events[:1]


def test_log_with_no_events(tmp_path, capsys):
    """GIVEN no catalog commits
    WHEN log runs
    THEN it says so"""
    repo = build_repo(tmp_path, [])
    assert run(repo, capsys, "log")[1] == "no catalog events yet\n"


def test_people_rename_renames_a_named_line_everywhere(tmp_path, capsys):
    """GIVEN a line a person named, misspelt
    WHEN people-rename renames them (dry run first)
    THEN readers see the new name, and the record itself is not rewritten
    WHEN asked for a name nobody has used without --new-person
    THEN it is refused"""
    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    make_playable(media / "call.mp4")
    assert steno.sweep(repo) == 1
    record = steno.record_path(repo, steno.machine_id(), media / "call.mp4")
    data = json.loads(record.read_text(encoding="utf-8"))
    data["segments"][0]["speaker"] = {"name": "Doe, Jnae", "source": "human", "score": None}
    record.write_text(json.dumps(data), encoding="utf-8")
    before = record.read_bytes()

    assert "would change: 1 segments in 1 records" in run(
        repo, capsys, "people-rename", "Doe, Jnae", "Doe, Jane", "--dry-run", "--new-person")[1]
    code, _, err = run(repo, capsys, "people-rename", "Doe, Jnae", "Yu, Yan")
    assert code == 1 and "new person" in err
    assert run(repo, capsys, "people-rename", "Doe, Jnae", "Doe, Jane", "--new-person")[0] == 0
    from steno import labels
    assert labels.read_record(repo, record)["segments"][0]["speaker"] == {
        "name": "Doe, Jane", "source": "human", "score": None}
    assert record.read_bytes() == before

def test_first_adds_lists_and_clears(swept, capsys):
    """GIVEN a queued recording
    WHEN first adds it twice, lists, and clears
    THEN it is listed once
    THEN a missing file is refused
    THEN the list is empty after --clear"""
    repo, media = swept
    _, out, _ = run(repo, capsys, "first", str(media / "b.mp4"))
    assert f"queued first: {(media / 'b.mp4').resolve()}" in out
    assert "already on the list" in run(repo, capsys, "first", str(media / "b.mp4"))[1]
    assert steno.priority_list(repo) == [(str((media / "b.mp4").resolve()), True)]
    assert "1 recording(s) queued to go first" in run(repo, capsys, "first")[1]
    with pytest.raises(SystemExit, match="no such file"):
        cli.main(["first", str(media / "nope.mp4")], repo)
    assert run(repo, capsys, "first", "--clear")[1] == "priority list cleared\n"
    assert run(repo, capsys, "first")[1] == "priority list is empty\n"


def git_subjects(repo):
    return subprocess.run(["git", "-C", str(repo), "log", "--format=%s"],
                          capture_output=True, text=True, check=True).stdout


def test_an_ignored_pattern_is_never_transcribed(tmp_path, capsys):
    """GIVEN a watched root with a recording under tmp/ and one beside it
    WHEN `steno ignore '**/tmp/**'` runs, twice
    THEN it is added once and committed
    WHEN the sweep runs
    THEN only the recording outside tmp/ is catalogued"""
    media = tmp_path / "media"
    (media / "tmp").mkdir(parents=True)
    make_playable(media / "tmp" / "scratch.mp4")
    make_playable(media / "keep.mp4", seconds=2)
    repo = build_repo(tmp_path, [media])
    assert run(repo, capsys, "ignore", "**/tmp/**")[1] == "added: **/tmp/**\n"
    assert run(repo, capsys, "ignore", "**/tmp/**")[1] == "already present: **/tmp/**\n"
    assert "ignore: **/tmp/**" in git_subjects(repo)
    assert steno.sweep(repo) == 1
    assert [p.name for p in steno.records_dir(repo).rglob("*.json")] == ["keep.mp4.json"]


def test_ignore_sha_records_the_hash_lowercased_and_commits(tmp_path, capsys):
    """GIVEN a hash typed in upper case
    WHEN ignore-sha runs
    THEN it is stored lower case
    THEN the change is committed"""
    repo = build_repo(tmp_path, [])
    assert run(repo, capsys, "ignore-sha", "ABCDEF")[1] == "added: abcdef\n"
    assert "ignore-sha: ABCDEF" in git_subjects(repo)


def test_render_prints_a_transcript_or_exits_with_why_not(swept, capsys):
    """GIVEN one transcribed and one queued recording
    WHEN each is rendered by its media path
    THEN the transcribed one prints as TSV
    THEN the queued one exits with the not-yet code"""
    repo, media = swept
    code, out, _ = run(repo, capsys, "render", str(media / "a.mp4"), "--format", "tsv")
    assert code == 0 and out.startswith("start\tend\ttext\n")
    assert run(repo, capsys, "render", str(media / "b.mp4"))[0] == cli.EXIT_NO_RECORD_YET


def test_a_dropped_record_is_redone_by_the_next_sweep(swept, capsys):
    """GIVEN a transcribed recording
    WHEN reindex, then drop, run on its record
    THEN the record and its hash entry are gone
    THEN dropping it again is refused
    WHEN the sweep runs
    THEN the record is back"""
    repo, media = swept
    record = steno.record_path(repo, steno.machine_id(), media / "a.mp4")
    assert "indexed 1 record(s)" in run(repo, capsys, "reindex")[1]
    assert "the next sweep will reprocess" in run(repo, capsys, "drop", str(record))[1]
    assert not record.exists() and steno.hash_index(repo) == {}
    with pytest.raises(SystemExit, match="no such record"):
        cli.main(["drop", str(record)], repo)
    assert run(repo, capsys, "sweep")[0] == 0
    assert record.exists()


def test_retry_with_nothing_failed_says_so_and_the_sweep_consumes_it(swept, capsys):
    """GIVEN nothing set aside
    WHEN retry runs
    THEN it says nothing has failed and leaves the retry sentinel
    WHEN the sweep runs
    THEN the sentinel is consumed"""
    repo, _ = swept
    assert "nothing has failed" in run(repo, capsys, "retry")[1]
    assert (repo / steno.RETRY_FILE).exists()
    assert run(repo, capsys, "sweep")[0] == 0
    assert not (repo / steno.RETRY_FILE).exists()


def test_delete_removes_media_but_not_the_record(swept, capsys):
    """GIVEN a transcribed recording
    WHEN delete --yes runs on its media
    THEN the media is gone
    THEN the record stays"""
    repo, media = swept
    assert run(repo, capsys, "delete", str(media / "a.mp4"), "--yes")[0] == 0
    assert not (media / "a.mp4").exists()
    assert steno.record_path(repo, steno.machine_id(), media / "a.mp4").exists()


def test_every_command_refuses_a_repo_with_no_records(tmp_path):
    """GIVEN a directory with no records/
    WHEN status runs
    THEN it refuses, naming the missing directory
    WHEN merge runs on a real repo
    THEN it says it is deferred"""
    with pytest.raises(SystemExit, match="no records directory"):
        cli.main(["status"], tmp_path)
    with pytest.raises(SystemExit, match="deferred"):
        cli.main(["merge"], build_repo(tmp_path, []))


def test_sync_without_a_remote_fails_loudly(tmp_path, capsys):
    """GIVEN a repo with no origin
    WHEN sync runs
    THEN it exits 1 saying so
    THEN sync health says no remote is configured"""
    repo = build_repo(tmp_path, [])
    code, _, err = run(repo, capsys, "sync")
    assert code == 1 and "no 'origin' remote" in err
    assert steno.sync_health(repo) == "no remote configured"


def test_sync_pulls_and_pushes_against_a_real_bare_repo(swept, capsys):
    """GIVEN an origin that is a local bare repo
    WHEN sync runs
    THEN this machine's unsent commits reach it
    THEN status stops counting them as unsent"""
    repo, _ = swept
    origin = repo.parent / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    steno.git(repo, "remote", "add", "origin", str(origin))
    steno.git(repo, "push", "-q", "origin", "main")
    assert steno.sync_health(repo) == "never synced"

    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "lost: x"],
                   check=True)
    code, _, err = run(repo, capsys, "sync")
    assert code == 0 and "synced — nothing to send" in err, err
    head = subprocess.run(["git", "-C", str(origin), "log", "-1", "--format=%s", "main"],
                          capture_output=True, text=True, check=True).stdout.strip()
    assert head == "lost: x"
    assert run_json(repo, capsys, "status")["sync"] == "last 0m ago, 0 record(s) not yet sent"


def test_gear_sets_one_stage_and_shows_them_all(tmp_path, capsys, monkeypatch):
    """GIVEN every stage in turbo, on battery, with no recall or speakers in config
    WHEN `steno gear` sets embed-transcript to normal, twice, then transcribe off
    THEN only the stage named changes, in the file the sweep reads
    THEN the text says why a stage is not running, and --json and status agree
    THEN half a request is refused and nothing is committed"""
    repo = build_repo(tmp_path, [])        # build_repo puts every stage in turbo
    for where in (steno, steno.state):      # the CLI's text, and the gate itself
        monkeypatch.setattr(where, "on_battery", lambda: True)
    commits = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "HEAD"],
                             capture_output=True, text=True).stdout

    _, out, _ = run(repo, capsys, "gear", "embed-transcript", "normal")
    assert out.splitlines() == [
        "transcribe           turbo",
        'embed-transcript     normal   (not enabled here: config "recall")',
        'embed-frames         turbo    (not enabled here: config "recall")',
        'speaker-diarization  turbo    (not enabled here: config "diarizen")',
        "  the daemon follows it from its next file (embed-transcript: normal).",
    ]
    assert run(repo, capsys, "gear", "embed-transcript", "normal")[0] == 0, "twice is fine"
    assert steno.gear("embed-transcript", repo) == "normal"
    assert run_json(repo, capsys, "gear", "transcribe", "off")[0] == {
        "stage": "transcribe", "gear": "off", "enabled": True}
    assert run_json(repo, capsys, "status")["stages"] == run_json(repo, capsys, "gear")
    (repo / "config" / f"{steno.machine_id()}.json").write_text(json.dumps(
        {**steno.load_config(repo), "recall": True}), encoding="utf-8")
    assert "embed-transcript     normal   (paused: on battery)" in run(repo, capsys, "gear")[1]
    with pytest.raises(SystemExit, match="a stage and a gear, or neither"):
        run(repo, capsys, "gear", "transcribe")
    assert subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "HEAD"],
                          capture_output=True, text=True).stdout == commits, \
        "a gear never commits"


@pytest.mark.parametrize("sentinel", ["GEARS_FILE", "TURBO_FILE"])
def test_the_gears_are_per_machine_so_git_ignores_them(sentinel):
    """GIVEN steno's own repo
    WHEN git is asked about the gears file, and the turbo sentinel it replaced
    THEN each is ignored and untracked, so one machine's gear never rides a commit"""
    here = Path(__file__).resolve().parent.parent
    name = getattr(steno, sentinel)
    ignored = subprocess.run(["git", "-C", str(here), "check-ignore", "-q", name])
    tracked = subprocess.run(["git", "-C", str(here), "ls-files", "--error-unmatch", name],
                             capture_output=True)
    assert ignored.returncode == 0 and tracked.returncode != 0
