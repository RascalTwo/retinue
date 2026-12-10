"""Browsing the catalog: the listing across machines, full-text search, one transcript.

Real temp repos (test_sweep.build_repo) with records written as the sweep writes them;
the CLI's --json and the API must say the same thing. The index is real SQLite in a
temp STENO_INDEX_DIR (conftest).
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import steno  # noqa: E402
from steno import browse, labels  # noqa: E402
from steno.api import create_app  # noqa: E402
from test_cli import run, run_json, write_record  # noqa: E402
from test_sweep import build_repo  # noqa: E402


def seg(start, text, speaker=None, **flat):
    out = {"start": start, "end": start + 2, "text": text, **flat}
    if speaker is not None:
        out["speaker"] = speaker
    return out


@pytest.fixture
def catalog(tmp_path):
    """Two machines, dated and undated paths, one absent, one with speakers."""
    repo = build_repo(tmp_path, [])
    write_record(repo, "mac/home/j/2026-09-01 09-00-00.mkv.json", media="present",
                 language="en", text=" the budget meeting",
                 segments=[seg(0, " Welcome everyone."),
                           seg(2, " The budget is due Friday.",
                               {"name": "Doe, Jane", "source": "human", "score": None}),
                           seg(4, " Budgets again?",
                               {"name": None, "source": "human", "score": None, "verdict": "reject"})])
    write_record(repo, "pc/D/media/2025-03-10 18-30-00.mkv.json", media="absent",
                 text=" old call", segments=[seg(0, " budgeting talk on the old call")])
    write_record(repo, "pc/D/project/record/20220331/08/16.mp4.json", media="present",
                 text=" undated", segments=[seg(0, " nothing to see")])
    write_record(repo, "pc/G/misc/notes.mkv.json", media="present", text=" x",
                 segments=[seg(0, " nobody named")])
    return repo


def api(repo):
    return TestClient(create_app(repo), base_url="http://127.0.0.1")


def names(listing):
    return [r["record"] for r in listing["records"]]


def test_recorded_at_reads_the_date_from_the_path():
    assert browse.recorded_at("m/2026-09-01 09-00-00.mkv.json") == "2026-09-01T09:00:00"
    assert browse.recorded_at("m/x/20220331/08/16.mp4.json") == "2022-03-31"
    assert browse.recorded_at("m/2019/notes.mkv.json") is None


def test_recordings_lists_every_machine_newest_first_and_filters(catalog, capsys):
    """Given records on two machines, the listing holds all of them, dated newest first
    and undated last, and each filter narrows it; the CLI --json is the API's body."""
    everything = run_json(catalog, capsys, "recordings")
    assert everything == api(catalog).get("/api/recordings").json()
    assert everything["machines"] == ["mac", "pc"] and everything["total"] == 4
    assert names(everything) == ["mac/home/j/2026-09-01 09-00-00.mkv.json",
                                 "pc/D/media/2025-03-10 18-30-00.mkv.json",
                                 "pc/D/project/record/20220331/08/16.mp4.json",
                                 "pc/G/misc/notes.mkv.json"]
    first = everything["records"][0]
    assert first | {"media_path": None} == {
        "record": "mac/home/j/2026-09-01 09-00-00.mkv.json", "machine": "mac",
        "name": "2026-09-01 09-00-00.mkv", "media_path": None,
        "recorded": "2026-09-01T09:00:00", "media": "present", "language": "en",
        "duration": 6, "segments": 3, "chars": len(" the budget meeting"), "speakers": True,
        "capture": None}
    assert first["media_path"].endswith("/home/j/2026-09-01 09-00-00.mkv")

    cases = [  # (CLI argv, the same as API params, expected records)
        (["--machine", "mac"], {"machine": "mac"},
         ["mac/home/j/2026-09-01 09-00-00.mkv.json"]),
        (["--status", "absent"], {"status": "absent"},
         ["pc/D/media/2025-03-10 18-30-00.mkv.json"]),
        (["--status", "has-speakers"], {"status": "has-speakers"},
         ["mac/home/j/2026-09-01 09-00-00.mkv.json"]),
        (["--since", "2022-03-31", "--until", "2025-03-10"],
         {"since": "2022-03-31", "until": "2025-03-10"},
         ["pc/D/media/2025-03-10 18-30-00.mkv.json",
          "pc/D/project/record/20220331/08/16.mp4.json"]),
        (["-n", "1", "--offset", "1"], {"limit": 1, "offset": 1},
         ["pc/D/media/2025-03-10 18-30-00.mkv.json"]),
    ]
    for argv, params, expected in cases:
        got = run_json(catalog, capsys, "recordings", *argv)
        assert names(got) == expected, argv
        assert api(catalog).get("/api/recordings", params=params).json() == got, argv
    transcribed = run_json(catalog, capsys, "recordings", "--status", "transcribed")
    assert transcribed["total"] == 3
    assert api(catalog).get("/api/recordings", params={"status": "gone"}).status_code == 422

    code, text, _ = run(catalog, capsys, "recordings", "--status", "absent")
    assert code == 0 and "2025-03-10 18:30  pc  pc/D/media/2025-03-10 18-30-00.mkv.json  [absent]" in text
    assert "1-1 of 1" in text


def test_the_index_follows_the_records_it_was_built_from(catalog):
    """Given a listing already indexed, when a record is edited, added or removed, the
    next call sees it: the index is a cache refreshed by stat, never a source."""
    assert browse.search(catalog, "Friday")["total"] == 1
    path = write_record(catalog, "mac/home/j/2026-09-01 09-00-00.mkv.json", media="absent",
                        segments=[seg(0, " rewritten entirely, now about Saturday")])
    assert browse.search(catalog, "Friday")["total"] == 0
    assert browse.search(catalog, "Saturday")["total"] == 1
    assert browse.recordings(catalog, status="absent")["total"] == 2
    path.unlink()
    write_record(catalog, "mac/home/j/2026-09-02 10-00-00.mkv.json", text=" new",
                 segments=[seg(0, " Saturday again")])
    assert [r["record"] for r in browse.search(catalog, "saturday")["results"]] == [
        "mac/home/j/2026-09-02 10-00-00.mkv.json"]
    assert browse.recordings(catalog)["total"] == 4


def test_has_speakers_follows_human_decisions_in_the_overlays(catalog):
    """Given a listing already indexed and a record nobody has named, when a human names a
    line of it (an overlay decision, the record untouched), then the next listing counts it
    as having speakers.

    Falsifier: the index reading the raw record alone, so a reviewed recording stays
    "no speakers" until something rewrites its file.
    """
    rel = "pc/D/project/record/20220331/08/16.mp4.json"
    assert rel not in names(browse.recordings(catalog, status="has-speakers"))
    s = seg(0, " nothing to see")
    labels.path(catalog).parent.mkdir(exist_ok=True)
    labels.write(catalog, {"labels": {f"{rel}#0": labels.entry(
        s, {"name": "Moe, Max", "source": "human", "score": None}, 1.0)}, "aliases": {}})
    assert rel in names(browse.recordings(catalog, status="has-speakers"))


def test_search_finds_segments_by_word_prefix_grouped_by_record(catalog, capsys):
    """Given "budget" said in two recordings, search returns both, newest first, each
    with its matching segments, their times and the spans to highlight."""
    found = run_json(catalog, capsys, "search", "BUDGET")
    assert found == api(catalog).get("/api/search", params={"q": "BUDGET"}).json()
    assert found["total"] == 2
    newest, older = found["results"]
    assert (newest["record"], newest["hits"]) == ("mac/home/j/2026-09-01 09-00-00.mkv.json", 2)
    assert newest["matches"] == [
        {"index": 1, "start": 2, "end": 4, "text": " The budget is due Friday.",
         "marks": [[5, 11]]},
        {"index": 2, "start": 4, "end": 6, "text": " Budgets again?", "marks": [[1, 8]]}]
    assert older["machine"] == "pc" and older["matches"][0]["marks"] == [[1, 10]]

    both = browse.search(catalog, "budget friday")
    assert [m["index"] for r in both["results"] for m in r["matches"]] == [1]
    assert browse.search(catalog, "budget", machine="pc")["total"] == 1
    assert browse.search(catalog, "budget", limit=1, offset=1)["results"][0]["machine"] == "pc"
    assert browse.search(catalog, "zebra")["total"] == 0
    assert browse.search(catalog, '"*) OR (')["total"] == 0     # punctuation is not syntax

    code, text, _ = run(catalog, capsys, "search", "friday")
    assert code == 0 and "    00:02  The budget is due Friday." in text and "1 recording(s)" in text


def test_marks_merge_overlapping_terms():
    assert browse.marks("Budget budgeting", ["budget", "budg"]) == [[0, 6], [7, 16]]


def test_transcript_carries_every_segment_with_its_human_label(catalog, capsys):
    """Given a line a person named, one they marked not a person, and one nobody named, the
    transcript returns each with its label as recorded."""
    rel = "mac/home/j/2026-09-01 09-00-00.mkv.json"
    got = run_json(catalog, capsys, "transcript", rel)
    assert got == api(catalog).get("/api/transcript", params={"record": rel}).json()
    assert got["record"] == rel and got["recorded"] == "2026-09-01T09:00:00"
    assert [(ln["index"], ln["speaker"]) for ln in got["lines"]] == [
        (0, None),
        (1, {"name": "Doe, Jane", "source": "human", "score": None}),
        (2, {"name": None, "source": "human", "score": None, "verdict": "reject"})]
    absolute = str(steno.records_dir(catalog) / rel)
    assert run_json(catalog, capsys, "transcript", absolute) == got


    code, text, _ = run(catalog, capsys, "transcript", rel)
    assert code == 0
    assert "00:02  [Doe, Jane] The budget is due Friday." in text
    assert "00:04  [not a person] Budgets again?" in text

    missing = api(catalog).get("/api/transcript", params={"record": "pc/nope.mkv.json"})
    assert (missing.status_code, missing.json()["detail"]) == (404, {"status": "no-such-record"})
    code, _, err = run(catalog, capsys, "transcript", "pc/nope.mkv.json")
    assert code == 4 and "no such record" in err
    escape = api(catalog).get("/api/transcript", params={"record": "../config/x.json"})
    assert escape.status_code == 404


def test_an_unreadable_record_is_skipped_not_fatal(catalog, capsys):
    """GIVEN one record that is not valid JSON among four good ones
    WHEN the catalog is listed and searched
    THEN the four good ones are listed and the bad one is reported on stderr
    THEN search still finds what the good ones said"""
    bad = steno.records_dir(catalog) / "pc/broken.mkv.json"
    bad.write_text("{not json", encoding="utf-8")
    assert browse.recordings(catalog)["total"] == 4
    assert "unreadable" in capsys.readouterr().err
    assert browse.search(catalog, "budget")["total"] == 2


def test_a_query_with_no_words_matches_nothing(catalog):
    """GIVEN a catalog with transcripts
    WHEN the query is empty, or only punctuation
    THEN nothing matches, rather than everything"""
    for query in ("", "   ", "?!"):
        assert browse.search(catalog, query)["total"] == 0, query


# --- the index under concurrency --------------------------------------------------------


def test_a_record_vanishing_mid_walk_is_skipped(catalog):
    """Given a dangling record link (listed by the walk, gone by its stat), the
    listing still answers, without it."""
    (steno.records_dir(catalog) / "mac" / "ghost.mkv.json").symlink_to("/nonexistent")
    assert browse.recordings(catalog)["total"] == 4


def test_an_unchanged_catalog_is_read_without_the_write_lock(catalog, tmp_path,
                                                             monkeypatch):
    """Given a built index and another writer holding its lock, when nothing on disk
    changed, then listing answers at once rather than queueing behind the writer."""
    import sqlite3
    import threading

    monkeypatch.setenv("STENO_INDEX_DIR", str(tmp_path / "index"))
    browse.recordings(catalog)
    [index] = list((tmp_path / "index").glob("*.sqlite"))
    other = sqlite3.connect(index, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    got = []
    reader = threading.Thread(target=lambda: got.append(browse.recordings(catalog)["total"]),
                              daemon=True)
    try:
        reader.start()
        reader.join(5)
        assert got == [4], "the listing waited for the write lock"
        assert other.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        other.execute("ROLLBACK")
        other.close()
        reader.join(30)
    assert (tmp_path / "index").stat().st_mode & 0o777 == 0o700


def test_a_cold_build_across_several_batches_indexes_every_record(tmp_path):
    repo = build_repo(tmp_path, [])
    for i in range(browse.BATCH * 2 + 7):
        write_record(repo, f"mac/bulk/{i:04d}.mkv.json", text=f" word{i}",
                     segments=[seg(0, f" word{i} here")])
    assert browse.recordings(repo)["total"] == browse.BATCH * 2 + 7
    assert browse.search(repo, f"word{browse.BATCH * 2 + 6}")["total"] == 1
