"""steno embed: keeping recall's store level with the catalog, and search --meaning.

recall itself is faked: a script that keeps what it was given in a JSON file beside it,
so these tests check steno's half (the diff, the pushes, the mapping) without Ollama.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import steno  # noqa: E402
from steno import embed  # noqa: E402
from steno.paths import record_relpath  # noqa: E402
from test_cli import run, run_json, write_record  # noqa: E402
from test_sweep import build_repo  # noqa: E402

FAKE_RECALL = """
import json, pathlib, sys
st = pathlib.Path(__file__).with_suffix(".state.json")
s = json.loads(st.read_text()) if st.exists() else {"docs": {}, "puts": {}, "calls": []}
cmd, store, args = sys.argv[1], sys.argv[2], sys.argv[3:]
s["calls"].append([cmd, store, *args])
docs, puts = s["docs"].setdefault(store, {}), s["puts"].setdefault(store, {})
if cmd == "docs":
    print(json.dumps(docs))
elif cmd == "put":
    for line in sys.stdin:
        d = json.loads(line)
        docs[d["doc"]] = d["meta"]
        puts[d["doc"]] = d
        for c in d.get("chunks", []):
            assert pathlib.Path(c["image"]).is_file(), "an image must exist while recall reads it"
            assert pathlib.Path(c["ocr"]).is_file(), "so must the full-size frame recall reads the text of"
elif cmd == "drop":
    assert args, "an empty drop empties the whole store"
    for d in args:
        del docs[d]
elif cmd == "search":
    print(json.dumps([{"doc": "m/2026-09-01 09-00-00.mkv.json", "score": 0.03,
                       "chunk": {"start": 62.0, "end": 90.0}, "text": " the budget is due",
                       "meta": {"recorded": "2026-09-01T09:00:00"}}]))
st.write_text(json.dumps(s))
"""


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(embed, "REPO", tmp_path)  # its own lock: a real backfill may hold steno's
    (tmp_path / "daemon").mkdir()  # spawn logs there
    repo = build_repo(tmp_path, [])
    fake = tmp_path / "recall.py"
    fake.write_text(FAKE_RECALL, encoding="utf-8")
    config = repo / "config" / f"{steno.machine_id()}.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "recall": str(fake), "machine": "m"}))
    seg = {"start": 0, "end": 2, "text": " Welcome.", "speaker": {"name": "Doe, Jane"}}
    write_record(repo, "m/2026-09-01 09-00-00.mkv.json", segments=[seg])
    write_record(repo, "m/silent.mkv.json")  # no transcript
    return repo, fake.with_suffix(".state.json")


def state(path):
    return json.loads(path.read_text())


def test_sync_puts_what_changed_drops_what_is_gone_and_then_does_nothing(catalog, capsys):
    """GIVEN two records, one with no transcript, and an empty recall
    WHEN steno embed runs, runs again, then a record changes and another is deleted
    THEN the first run puts both, the second puts nothing, the third puts one and drops one
    THEN recall gets start/end/text (a named line led by its name), a version and the date"""
    repo, held = catalog
    assert run_json(repo, capsys, "embed", "transcripts") == {"transcripts": {"put": 2, "dropped": 0, "held": 0}}
    assert state(held)["puts"]["steno"]["m/2026-09-01 09-00-00.mkv.json"]["segments"] == [
        {"start": 0, "end": 2, "text": "[Doe, Jane] Welcome."}]
    assert state(held)["docs"]["steno"]["m/2026-09-01 09-00-00.mkv.json"]["recorded"] == "2026-09-01T09:00:00"

    assert run_json(repo, capsys, "embed", "transcripts") == {"transcripts": {"put": 0, "dropped": 0, "held": 2}}
    assert state(held)["calls"][-1] == ["docs", "steno"]  # no put, no drop: nothing to do

    write_record(repo, "m/silent.mkv.json", segments=[{"start": 0, "end": 1, "text": " now"}])
    (steno.records_dir(repo) / "m/2026-09-01 09-00-00.mkv.json").unlink()
    assert run_json(repo, capsys, "embed", "transcripts") == {"transcripts": {"put": 1, "dropped": 1, "held": 2}}
    assert list(state(held)["docs"]["steno"]) == ["m/silent.mkv.json"]


def test_a_name_given_in_review_re_embeds_that_recording_alone(catalog, capsys):
    """GIVEN an embedded catalog
    WHEN a person names a line in review (this machine's overlay), and later renames them
    THEN only that recording is put again, its line led by the name; the rename puts it again
    THEN a run with nothing new puts nothing

    Falsifier: names left out of search because the record file itself never changed.
    """
    from steno import labels
    repo, held = catalog
    run_json(repo, capsys, "embed", "transcripts")
    rel = "m/silent.mkv.json"
    write_record(repo, rel, segments=[{"start": 0, "end": 1, "text": " budget is due"}])
    run_json(repo, capsys, "embed", "transcripts")
    seg = json.loads((steno.records_dir(repo) / rel).read_text())["segments"][0]
    labels.write(repo, {"labels": {f"{rel}#0": labels.entry(
        seg, {"name": "Roe, Rick", "source": "human", "score": None}, 1.0)}, "aliases": {}})
    assert run_json(repo, capsys, "embed", "transcripts")["transcripts"]["put"] == 1
    assert state(held)["puts"]["steno"][rel]["segments"][0]["text"] == "[Roe, Rick] budget is due"
    own = labels.read(repo)
    own["aliases"]["Roe, Rick"] = {"name": "Roe, Richard", "at": 2.0}
    labels.write(repo, own)
    assert run_json(repo, capsys, "embed", "transcripts")["transcripts"]["put"] == 1
    assert state(held)["puts"]["steno"][rel]["segments"][0]["text"] == "[Roe, Richard] budget is due"
    assert run_json(repo, capsys, "embed", "transcripts")["transcripts"]["put"] == 0


def test_backfill_puts_the_newest_recording_first(catalog, capsys):
    """GIVEN records whose path order is not their time order, and one with no date
    WHEN steno embed runs
    THEN recall gets them newest first, the undated one last"""
    repo, held = catalog
    write_record(repo, "m/2026-10-01 08-00-00.mkv.json")
    write_record(repo, "z/2026-10-02 08-00-00.mkv.json")  # the other machine's: its own part has it
    run_json(repo, capsys, "embed", "transcripts")
    assert list(state(held)["puts"]["steno"]) == [
        "m/2026-10-01 08-00-00.mkv.json", "m/2026-09-01 09-00-00.mkv.json", "m/silent.mkv.json"]

def test_each_half_runs_once_at_a_time_without_blocking_the_other(catalog, capsys, monkeypatch):
    """GIVEN a frames embed holds its lock
    WHEN steno embed runs
    THEN frames says it is already running and transcripts still syncs"""
    repo, held = catalog
    monkeypatch.setattr(steno.state, "on_battery", lambda: False)
    ran = embed.locked(lambda: run(repo, capsys, "embed"), "frames")
    assert ran is not None and ran[:2] == (0, "steno embed frames: already running\n")
    assert [c[0] for c in state(held)["calls"]] == ["docs", "put"]  # transcripts only


def test_search_meaning_maps_recall_hits_to_recordings(catalog, capsys):
    repo, _ = catalog
    assert run_json(repo, capsys, "search", "when is the budget due", "--meaning") == {"results": [
        {"record": "m/2026-09-01 09-00-00.mkv.json", "name": "2026-09-01 09-00-00.mkv",
         "recorded": "2026-09-01T09:00:00", "score": 0.03, "start": 62.0,
         "text": " the budget is due"}]}
    assert run(repo, capsys, "search", "budget", "--meaning")[1].startswith(
        "2026-09-01 09-00-00.mkv  @01:02\n    the budget is due")
    with pytest.raises(SystemExit, match="keyword-search only"):
        run(repo, capsys, "search", "budget", "--meaning", "--machine", "m")


def test_without_recall_in_the_config_nothing_embeds(tmp_path, capsys, monkeypatch):
    repo = build_repo(tmp_path, [])
    started = []
    monkeypatch.setattr(embed.subprocess, "Popen", lambda *a, **k: started.append(a))
    embed.spawn(repo)
    assert started == []
    with pytest.raises(SystemExit, match="not enabled"):
        run(repo, capsys, "embed")
    with pytest.raises(SystemExit, match="not enabled"):
        run(repo, capsys, "search", "x", "--meaning")


def test_after_a_sweep_embed_is_started_and_not_waited_for(catalog, monkeypatch):
    repo, _ = catalog
    started = []
    monkeypatch.setattr(embed, "runs_now", lambda stage, repo: True)
    monkeypatch.setattr(embed.subprocess, "Popen", lambda argv, **kw: started.append((argv, kw)))
    embed.spawn(repo)
    assert [argv[-2:] for argv, _ in started] == [["embed", "transcripts"], ["embed", "frames"]]
    assert all(kw["start_new_session"] for _, kw in started)
    monkeypatch.setattr(embed.os, "name", "nt")  # Windows: no sessions; its own group, no console
    assert embed.detached() == {"creationflags": 0x208}
    asked = []
    monkeypatch.setattr(embed, "runs_now", lambda stage, repo: asked.append(stage) or stage == "embed-frames")
    embed.spawn(repo)
    assert asked == ["embed-transcript", "embed-frames"], "each half asks its own stage"
    assert len(started) == 3 and started[-1][0][-1] == "frames"


@pytest.fixture
def video(catalog, tmp_path, monkeypatch):
    """A 3 s video with a keyframe each second, and its record on this machine."""
    repo, held = catalog
    media = tmp_path / "media" / "2026-10-17 09-00-00.mkv"
    media.parent.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-t", "3",
                    "-c:v", "mpeg4", "-g", "10", str(media)], check=True)
    rel = record_relpath("m", media)
    write_record(repo, rel)
    monkeypatch.setattr(steno.state, "on_battery", lambda: False)
    monkeypatch.setattr(embed, "ocr_command", lambda: ["the-ocr"])
    return repo, held, media, rel


def test_frames_puts_every_keyframe_with_its_text_and_where_the_video_is(video, capsys):
    """GIVEN a 3 s video with keyframes at 0, 1 and 2 s, and two records with no video here
    WHEN steno embed frames runs, then runs again, then the video is deleted
    THEN recall gets one doc: three 640 px frames, each with its OCR text and span, put with the
    vision model and D97's dedupe; the second run puts nothing; the third drops it"""
    repo, held, media, rel = video
    assert run_json(repo, capsys, "embed", "frames") == {"frames": {"put": 1, "dropped": 0, "held": 0}}
    doc = state(held)["puts"]["frames"][rel]
    assert doc["meta"]["media"] == str(media) and doc["meta"]["machine"] == "m"
    assert doc["meta"]["recorded"] == "2026-10-17T09:00:00"
    assert [(c["meta"]["start"], c["meta"]["end"], Path(c["ocr"]).parent.name) for c in doc["chunks"]] == [
        (0.0, 1.0, "full"), (1.0, 2.0, "full"), (2.0, 10.3, "full")]
    put = next(c for c in state(held)["calls"] if c[0] == "put")
    assert put[2:] == ["--model", embed.FRAMES_MODEL, "--dedupe", "0.97", "--ocr", '["the-ocr"]']

    assert run_json(repo, capsys, "embed", "frames") == {"frames": {"put": 0, "dropped": 0, "held": 1}}
    media.unlink()
    assert run_json(repo, capsys, "embed", "frames") == {"frames": {"put": 0, "dropped": 1, "held": 1}}


def test_frames_stop_on_battery_in_normal_gear(video, capsys, monkeypatch):
    repo, held, _, _ = video
    steno.set_gear("embed-frames", "normal", repo)      # build_repo has every stage in turbo
    monkeypatch.setattr(steno.state, "on_battery", lambda: True)
    assert run_json(repo, capsys, "embed", "frames") == {"frames": {"put": 0, "dropped": 0, "held": 0}}
    assert "put" not in [c[0] for c in state(held)["calls"]]
