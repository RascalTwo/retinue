#!/usr/bin/env python3
"""The voice library's own checks: nothing unattended adds to it and a span enrols once. Also the media helpers other speaker tests build on."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import steno  # noqa: E402
from steno import speakers  # noqa: E402


def test_both_name_orders_are_one_person():
    assert speakers.name_keys("Doe, Jane") == speakers.name_keys("Jane Doe")
    assert speakers.name_key("roe,  RICK") == speakers.name_key("Roe, Rick")


def test_the_record_path_round_trips_to_its_media():
    """Given a record path, when the sweep looks for its media, then it finds the original."""
    for media in (Path("/home/j/Movies/a b.mkv"), Path("D:/media/clip.mkv")):
        rel = steno.record_relpath("m", media)
        rec = Path("/repo/records") / rel
        back = steno.media_for_record(Path("/repo"), rec, "m")
        assert str(back).replace("\\", "/") == str(media).replace("\\", "/"), (back, media)


def test_speakers_machine_id_matches_stenos():
    """A second implementation of machine_id silently broke config lookup once."""
    assert speakers.machine_id() == steno.machine_id()


def test_the_sweep_never_enrolls():
    """Given a sweep running unattended, when it groups a recording's voices, then the
    profile library is untouched: neither the sweep's voice pass nor steno.voices can reach
    an enrol call.

    Falsifier: an unattended pass adding voiceprints, so a misgrouped voice silently becomes
    the reference every future recording is compared against.
    """
    import inspect
    from steno import voices
    for src in (inspect.getsource(steno.voice_pass), inspect.getsource(voices)):
        assert "add_voiceprints(" not in src and "save_profile(" not in src


def test_a_span_enrols_once(tmp_path):
    """Given a voiceprint already in a profile, when the same span is added again (a
    retried review commit), then the profile still holds it once.
    Falsifier: a second copy of the clip would double its weight in every suggestion."""
    source = {"recording": "2026-08-14 09-30-56", "spans": [(1.0, 4.0), (9.0, 12.0)]}
    vecs = [[1.0, 0.0], [0.0, 1.0]]
    prof = speakers.add_voiceprints(speakers.own_profile(tmp_path, "Doe, Jane"), vecs, source, "mix")
    prof = speakers.add_voiceprints(prof, vecs, source, "mix")
    assert len(prof["voiceprints"]) == 2
    more = {"recording": source["recording"], "spans": [(20.0, 23.0)]}
    assert len(speakers.add_voiceprints(prof, [[0.5, 0.5]], more, "mix")["voiceprints"]) == 3


def test_each_machines_profile_files_union_into_one_person(tmp_path):
    """Given two machines' files for one person, when the library loads, then it is one
    person with both machines' voiceprints, once per span."""
    import json
    d = speakers.profiles_dir(tmp_path) / "doe-jane"
    d.mkdir(parents=True)
    for machine, spans in (("mac", [(1.0, 2.0)]), ("pc", [(1.0, 2.0), (5.0, 6.0)])):
        prof = speakers.add_voiceprints({"name": "Doe, Jane", "aliases": [], "voiceprints": []},
                                        [[1.0, 0.0]] * len(spans), {"recording": "r", "spans": spans}, "mix")
        (d / f"{machine}.json").write_text(json.dumps(prof))
    lib = speakers.load_profiles(tmp_path)
    assert list(lib) == ["doe-jane"] and len(lib["doe-jane"]["voiceprints"]) == 2
    assert speakers.people(tmp_path)[0]["machines"] == {"mac": 1, "pc": 2}


# --- shared by the voice and review tests ---------------------------------------

class FakeExtractor:
    """Stands in for sherpa-onnx's extractor: every stretch of audio embeds to one vector."""

    def __init__(self, vec):
        self.vec = vec

    def create_stream(self):
        return self

    def accept_waveform(self, rate, pcm):
        pass

    def input_finished(self):
        pass

    def is_ready(self, stream):
        return True

    def compute(self, stream):
        return self.vec


def _seg(start, end, **extra):
    return {"start": start, "end": end, "text": f" at {start}", **extra}


def meeting(path, seconds):
    """A black-video mkv with one tone track."""
    import subprocess as sp
    sp.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
            "-i", f"color=c=black:s=64x64:d={seconds}",
            "-f", "lavfi", "-i", f"sine=f=440:r=16000:d={seconds}",
            "-map", "0:v", "-map", "1:a", "-c:a", "pcm_s16le", "-pix_fmt", "yuv420p", "-shortest",
            str(path)], check=True)
    return path


def meeting_record(repo, media, n=4):
    import json as _json
    record = steno.record_path(repo, steno.machine_id(), media)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(_json.dumps({"text": "", "media": "present", "segments": [
        _seg(10 * i + 1, 10 * i + 5) for i in range(n)]}), encoding="utf-8")
    return record
