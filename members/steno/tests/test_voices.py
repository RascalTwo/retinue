#!/usr/bin/env python3
"""Voice groups (speaker pass v2): the pass groups voices and suggests, and never names."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from steno import speakers, voices  # noqa: E402
import steno  # noqa: E402
from test_speakers import FakeExtractor, _seg, meeting, meeting_record  # noqa: E402

np = pytest.importorskip("numpy")


def _prof(name, *vecs):
    return {"name": name, "aliases": [], "voiceprints": [{"vec": list(v)} for v in vecs]}


def test_a_line_joins_the_group_that_covers_most_of_it():
    """Given two groups' turns over a 6 s line, when it is assigned, then it joins the one
    covering more of it, and is not singled out when the other barely touches it."""
    turns = [(0.0, 6.5, "a"), (6.5, 20.0, "b")]
    assert voices.assign([_seg(1.0, 7.0)], turns) == [("a", False)]


def test_crosstalk_lines_are_reviewed_alone_and_short_clean_ones_are_not():
    """Given a 6 s line a second group covers 15% of, and a clean 2 s line, when assigned,
    then only the first is flagged to be reviewed on its own: every gold-set
    misattribution was crosstalk, and flagging short lines too sent 31% of a meeting to
    one-by-one review for no extra catch.

    Falsifier: the crosstalk line silently inheriting its group's name in review.
    """
    turns = [(0.0, 30.0, "a"), (12.0, 12.9, "b")]
    assert voices.assign([_seg(1.0, 3.0), _seg(10.0, 16.0)], turns) == [("a", False), ("a", True)]


def test_a_line_no_turn_touches_has_no_group():
    assert voices.assign([_seg(50.0, 55.0)], [(0.0, 10.0, "a")]) == [(None, False)]


def test_the_library_suggests_only_when_sure():
    """Given a library of two people, when a group's voice is near one and far from the
    other, then that name is suggested; near both, nothing is; with only one person
    enrolled, nothing is, since there is no runner-up to beat.

    Falsifier: a suggestion for a voice that sits between two colleagues, which review
    would then confirm with one keystroke.
    """
    a, b = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    lib = {"a": _prof("Ann", a, a, a), "b": _prof("Bob", b, b, b)}
    near_a = np.array([0.95, 0.31, 0.0])
    near_a /= np.linalg.norm(near_a)
    hint = voices.suggest(near_a, lib)
    assert hint is not None and hint["name"] == "Ann"
    between = np.array([1.0, 1.0, 0.0]) / np.sqrt(2)
    assert voices.suggest(between, lib) is None
    assert voices.suggest(near_a, {"a": lib["a"]}) is None
    assert voices.suggest(near_a, {}) is None


def test_a_big_profile_gives_a_stranger_no_extra_chances():
    """Given Alice with one lucky voiceprint near a stranger among many far ones, when the
    stranger is scored, then Alice's top-3 mean stays low and nothing is suggested."""
    stranger = np.array([1.0, 0.0, 0.0])
    lucky, far = np.array([0.9, 0.436, 0.0]), np.array([0.0, 0.0, 1.0])
    lib = {"c": _prof("Alice", lucky, *[far] * 50), "o": _prof("Other", far, far, far)}
    assert voices.suggest(stranger, lib) is None


def test_spread_clips_include_the_odd_one_out():
    """Given 20 lines in one voice and one in another, when 5 clips are picked, then the odd
    line is among them: a second person hiding in a group is heard."""
    rng = np.random.default_rng(0)
    vecs = [np.array([1.0, 0.0]) + rng.normal(0, 0.01, 2) for _ in range(20)] + [np.array([0.0, 1.0])]
    vecs = [v / np.linalg.norm(v) for v in vecs]
    picks = voices.spread(vecs, list(range(21)))
    assert len(picks) == 5 and 20 in picks


def test_grouping_names_no_one_and_keeps_human_labels():
    """Given a record with a human label, when groups are written, then no segment gains a
    `speaker`, the human label is untouched, V1 is the group with the most speech, and a
    line reviewed alone keeps its group but stays out of its clips and seconds.

    Falsifier: any `speaker` written by the pass, the one thing that would let automation
    misattribute.
    """
    human = {"name": "Poe, Pat", "source": "human", "score": None}
    rec = {"segments": [_seg(0, 4), _seg(5, 9, speaker=dict(human)), _seg(10, 12), _seg(20, 30)]}
    turns = [(0.0, 12.0, "short"), (11.5, 12.0, "x"), (19.0, 31.0, "long")]
    pcm = np.ones(16000 * 31, dtype=np.float32) * 0.1
    lib = {"a": _prof("Ann", [1.0, 0.0, 0.0]), "b": _prof("Bob", [0.0, 1.0, 0.0])}
    out = voices.group(rec, turns, pcm, FakeExtractor([1.0, 0.0, 0.0]), lib)
    segs = out["segments"]
    assert [s.get("speaker") for s in segs] == [None, human, None, None]
    assert [s["voice_group"] for s in segs] == ["V2", "V2", "V2", "V1"]
    assert segs[2].get("voice_alone") is True
    assert out["voice_groups"]["V1"]["seconds"] == 10.0
    assert out["voice_groups"]["V2"]["segments"] == 2 and 2 not in out["voice_groups"]["V2"]["clips"]
    assert out["voice_groups"]["V1"]["suggestion"]["name"] == "Ann"


def test_the_pass_writes_groups_and_a_human_label_made_meanwhile_stands(tmp_path):
    """Given a pass under way, when a human names a line while DiariZen runs (a review
    commit: this machine's overlay), then the record gains the groups and the pass mark,
    and readers still see the human's name.

    Falsifier: the pass folding a stale copy of the labels into the record, or dropping one.
    """
    from steno import labels
    media = meeting(tmp_path / "call.mkv", 45)
    record = meeting_record(tmp_path, media)
    rel = steno.paths.relpath_of(tmp_path, record)
    human = {"name": "Poe, Pat", "source": "human", "score": None}

    def diarizer(wav, config):
        assert Path(wav).stat().st_size > 16000 * 2 * 40, "the mix is the whole recording"
        seg = json.loads(record.read_text())["segments"][1]
        labels.write(tmp_path, {"labels": {f"{rel}#1": labels.entry(seg, human, 1.0)}, "aliases": {}})
        return [(0.0, 20.0, "0"), (20.0, 45.0, "1")]

    voices.analyze(media, record, tmp_path, {}, factory=lambda: FakeExtractor([1.0, 0.0, 0.0]),
                   diarizer=diarizer, now="2026-10-17T00:00:00+00:00")
    stored = json.loads(record.read_text())
    assert "speaker" not in stored["segments"][1], "labels stay in the overlay"
    assert labels.read_record(tmp_path, record)["segments"][1]["speaker"] == human
    assert [s["voice_group"] for s in stored["segments"]] == ["V1", "V1", "V2", "V2"]
    assert stored["voice_pass"]["groups"] == 2 and stored["voice_pass"]["at"].startswith("2026-10-17")


def test_the_pass_refuses_to_write_over_a_record_rewritten_meanwhile(tmp_path):
    """Given a pass under way, when the transcript itself changes (a re-transcription, a
    drop), then nothing is written: writing the old copy would undo it."""
    media = meeting(tmp_path / "call.mkv", 45)
    record = meeting_record(tmp_path, media)

    def diarizer(wav, config):
        data = json.loads(record.read_text())
        data["segments"][0]["text"] = " rewritten"
        record.write_text(json.dumps(data))
        return [(0.0, 45.0, "0")]

    with pytest.raises(voices.RecordChanged):
        voices.analyze(media, record, tmp_path, {}, factory=lambda: FakeExtractor([1.0, 0.0, 0.0]),
                       diarizer=diarizer)
    assert "voice_groups" not in json.loads(record.read_text())


def test_diarize_needs_an_interpreter_in_config(tmp_path):
    with pytest.raises(ValueError, match="diarizen"):
        voices.diarize(tmp_path / "x.wav", {})


def test_steno_voices_commits_once_and_refuses_a_second_run(swept):
    """Given a transcribed recording, when the voice pass runs, then the groups are
    committed as one commit; a second run is refused until forced."""
    from steno import actions
    from steno.gitops import git
    repo, media = swept
    target = str(media / "a.mp4")

    def diarizer(wav, config):
        return [(0.0, 999.0, "0")]

    fake = lambda: FakeExtractor([1.0, 0.0, 0.0])  # noqa: E731
    out = actions.voice_pass(repo, target, factory=fake, diarizer=diarizer)
    assert out["groups"] <= 1 and out["commit"]
    assert git(repo, "log", "-1", "--format=%s").stdout.startswith("voices: a.mp4")
    with pytest.raises(actions.Refused, match="already grouped"):
        actions.voice_pass(repo, target, factory=fake, diarizer=diarizer)
    actions.voice_pass(repo, target, force=True, factory=fake, diarizer=diarizer)  # forced: no refusal


# --- yielding the GPU, and the sweep ----------------------------------------------------------


def test_a_running_program_on_the_yield_list_is_found():
    """Given a pattern naming this test's own interpreter, when the machine is checked, then
    it is found; a pattern naming nothing running is not."""
    assert voices.busy([f"*{Path(sys.executable).name}*"])
    assert voices.busy(["*no-such-program-anywhere*"]) is None
    assert voices.busy([]) is None


def test_diarizen_never_starts_while_a_game_runs(tmp_path, monkeypatch):
    """Given a game already running, when DiariZen is asked for, then it is refused (Busy)
    without starting: the GPU belongs to the game."""
    monkeypatch.setattr(voices, "busy", lambda patterns: "game.exe")
    with pytest.raises(voices.Busy):
        voices.diarize(tmp_path / "x.wav", {"diarizen": {"python": sys.executable, "yield_to": ["*"]}})


def test_diarizen_is_stopped_when_a_game_starts(tmp_path, monkeypatch):
    """Given DiariZen running, when a game starts, then the worker is killed within a poll
    and the call raises Busy.

    Falsifier: the worker running on to the end beside the game, which reset the PC's GPU
    mid-game when VibeVoice did it (2026-10-16).
    """
    import time
    worker = tmp_path / "slow.py"
    worker.write_text("import time; time.sleep(60)")
    monkeypatch.setattr(voices, "WORKER", worker)
    checks = iter([None, None, "game.exe"])
    monkeypatch.setattr(voices, "busy", lambda patterns: next(checks, "game.exe"))
    t0 = time.monotonic()
    with pytest.raises(voices.Busy, match="stopped"):
        voices.diarize(tmp_path / "x.wav", {"diarizen": {"python": sys.executable, "yield_to": ["*"]}},
                       poll=0.2)
    assert time.monotonic() - t0 < 10


def test_the_sweep_sets_a_failing_recording_aside_and_pauses_for_a_game(swept, monkeypatch):
    """Given the speaker-diarization stage on, when DiariZen fails on a recording, then it is
    set aside and the next sweep does not retry it; when a game is running instead, then
    nothing is set aside and the pass just stops.

    Falsifier: a recording that always fails re-running DiariZen every sweep, every minute.
    """
    from steno import sweeper, state
    repo, _ = swept
    calls = []

    def boom(media, record, repo, config):
        calls.append(record)
        raise RuntimeError("out of memory")

    monkeypatch.setattr(voices, "analyze", boom)
    assert sweeper.voice_pass(repo, {"diarizen": {}}, limit=5) == 0
    assert len(calls) == 1 and len(state.load_state(repo)["voices_failed"]) == 1
    sweeper.voice_pass(repo, {"diarizen": {}}, limit=5)
    assert len(calls) == 1, "set aside: not retried"

    def game(media, record, repo, config):
        raise voices.Busy("game.exe is running")

    st = state.load_state(repo)
    st.pop("voices_failed")
    state.save_state(st, repo)
    monkeypatch.setattr(voices, "analyze", game)
    assert sweeper.voice_pass(repo, {"diarizen": {}}, limit=5) == 0
    assert not state.load_state(repo).get("voices_failed"), "a game is not a failure"


def test_a_recording_moved_away_mid_pass_is_skipped_not_set_aside(swept, monkeypatch):
    """Given a recording that is moved off this machine while DiariZen reads it, when the
    pass fails on it, then it is not set aside: moving files to the PC is routine.

    Falsifier: an entry in `voices_failed` for a file that only moved.
    """
    from steno import sweeper, state
    repo, _ = swept

    def moved(media, record, repo, config):
        media.unlink()
        raise RuntimeError("ffmpeg: No such file or directory")

    monkeypatch.setattr(voices, "analyze", moved)
    assert sweeper.voice_pass(repo, {"diarizen": {}}, limit=5) == 0
    assert not state.load_state(repo).get("voices_failed")


def test_the_sweep_groups_one_recording_and_commits_it(swept, monkeypatch):
    """Given the stage on and a transcribed recording, when the sweep's voice pass runs, then
    it groups that recording, commits it, and leaves it alone on the next pass."""
    from steno import sweeper
    from steno.gitops import git
    repo, _ = swept

    def diarizer(wav, config):
        return [(0.0, 999.0, "0")]

    real = voices.analyze
    monkeypatch.setattr(voices, "analyze", lambda media, record, repo, config: real(
        media, record, repo, config, factory=lambda: FakeExtractor([1.0, 0.0, 0.0]), diarizer=diarizer))
    assert sweeper.voice_pass(repo, {"diarizen": {}}, limit=5) == 1
    assert git(repo, "log", "-1", "--format=%s").stdout.startswith("voices: a.mp4")
    assert sweeper.voice_pass(repo, {"diarizen": {}}, limit=5) == 0, "already grouped"


def test_the_scorecard_grades_each_person_on_lines_from_their_other_recordings(tmp_path, monkeypatch):
    """Given named lines across recordings, when the library is graded, then each line is
    guessed without its own recording: Ann and Bob, heard in two, are right; Dan, whose two
    recordings sound nothing alike, is unnamed; Cat, heard once and close to Ann, is
    misnamed as Ann (Ann's "others named as them") and not testable; a voiceprint that says
    nothing of its recording is left out.

    Falsifier: a line guessed from its own recording (Cat right), or Cat's miss not on Ann.
    """
    monkeypatch.setenv("STENO_DATA", str(tmp_path))
    lines = {"Ann": [("a", [1, 0, 0]), ("b", [1, 0, 0])], "Bob": [("a", [0, 1, 0]), ("b", [0, 1, 0])],
             "Cat": [("c", [1, 0.75, 0])], "Dan": [("a", [0, 0, 1]), ("b", [0, -1, 0])]}
    for name, said in lines.items():
        prof = {"name": name, "aliases": [], "voiceprints": [
            {"vec": v, "from": {"recording": f"{r}.mkv", "start": 0, "end": 2}} for r, v in said]}
        if name == "Ann":
            prof["voiceprints"].append({"vec": [0, 0, 1]})
        speakers.save_profile(tmp_path, prof)
    rows = {r["name"]: r for r in voices.scorecard(tmp_path)}
    assert [r["name"] for r in voices.scorecard(tmp_path)] == ["Ann", "Bob", "Dan", "Cat"]
    pick = ("recordings", "lines", "right", "unnamed", "misnamed", "wrongly_theirs", "testable")
    assert {n: tuple(r[k] for k in pick) for n, r in rows.items()} == {
        "Ann": (2, 2, 2, 0, 0, 1, True), "Bob": (2, 2, 2, 0, 0, 0, True),
        "Dan": (2, 2, 0, 2, 0, 0, True), "Cat": (1, 1, 0, 0, 1, 0, False)}


def test_on_screen_hints_name_only_what_frames_agree_on_and_one_group_per_person():
    """Given four voice groups the library could not name and one it could, when each clip's
    frame is read, then a group gets `on_screen` only when 2+ frames agree and hold 2/3 of the
    answers; a name the screen gives two groups, or the library's own suggestion, is dropped
    (the recorder's lines read as the person on screen); a named group asks nothing; and no
    "vision" in config means no hints at all.

    Falsifier: a hint from one frame, from a split vote, or one person hinted on two groups.
    """
    said = {0: "Ann Lee", 1: "Ann Lee", 2: None,           # V1: 2 of 2 named: kept
            3: "Bob Ray", 4: "Cat Day", 5: "Bob Ray", 6: "Cat Day",   # V2: split 2/2: held back
            7: "Dan Oak", 8: "Dan Oak", 9: "Dan Oak",      # V3 and V4 both read as Dan: dropped
            10: "Dan Oak", 11: "Dan Oak",
            12: "Eve Fox", 13: "Eve Fox",                  # V5: but the library named it
            14: "Fay Elm"}                                 # V6: one frame alone: held back
    record = {"segments": [_seg(i, i + 1) for i in range(15)], "voice_groups": {
        "V1": {"clips": [0, 1, 2]}, "V2": {"clips": [3, 4, 5, 6]}, "V3": {"clips": [7, 8, 9]},
        "V4": {"clips": [10, 11]}, "V5": {"clips": [12, 13], "suggestion": {"name": "Eve Fox"}},
        "V6": {"clips": [14]}}}
    asked = []
    frame = lambda media, at: str(int(at)).encode()      # noqa: E731 - the clip's index as its "frame"
    def ask(jpg, vision):
        asked.append(int(jpg))
        return said[int(jpg)]
    assert voices.screen_hints("m.mkv", copy.deepcopy(record), {}, frame, ask) == record and asked == []
    out = voices.screen_hints("m.mkv", copy.deepcopy(record), {"vision": {"model": "x"}}, frame, ask)
    assert {g: e.get("on_screen") for g, e in out["voice_groups"].items()} == {
        "V1": {"name": "Ann Lee", "frames": 3, "agree": 2}, "V2": None, "V3": None, "V4": None, "V5": None,
        "V6": None}
    assert 12 not in asked and 13 not in asked


def test_a_group_hinted_from_the_screen_reads_as_probably_that_person():
    """Given an unnamed line whose group has only an on-screen hint, when rendered, then it
    carries the same unconfirmed marker as the library's guess, and the library's own
    suggestion wins where both exist."""
    seg = {"start": 0.0, "end": 2.0, "text": " hi", "voice_group": "V1"}
    assert steno.formats.probable(seg, {"V1": {"on_screen": {"name": "Ann Lee"}}}) == "Ann Lee"
    assert steno.formats.probable(seg, {"V1": {"on_screen": {"name": "Ann Lee"}, "suggestion": {"name": "Bo"}}}) == "Bo"
