"""The real API over a throwaway catalog, for web/tests/browser.ts. Not a test module.

Builds the repo with the same helpers as the pytest suite (real git, real ffmpeg, the
fake transcriber), sweeps part of it for real, serves `create_app` with the built
web/dist, and prints one JSON line {url, repo} once it answers. SIGTERM/SIGINT stops
it and deletes the repo.

`ssh` on this process's PATH is a fake that exits 255 (what ssh does when the host does
not answer), so a `media_hosts` entry the browser suite adds reaches a peer that is off.
"""

import json
import os
import signal
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import conftest  # noqa: E402,F401  strips GIT_* and STENO_DATA: never the live repos
import uvicorn  # noqa: E402

import steno  # noqa: E402
from steno import actions, speakers  # noqa: E402
from steno.api import create_app  # noqa: E402
from test_sweep import build_repo, make_playable  # noqa: E402


def build(tmp):
    media = Path(tmp) / "media"
    media.mkdir()
    repo = build_repo(tmp, [media])
    names = ["2026-09-01 09-00-00.mp4", "2026-09-02 09-00-00.mp4",
             "2026-09-03 09-00-00.mp4", "2026-09-04 09-00-00.mp4"]
    for seconds, name in enumerate(names, start=1):     # distinct bytes: no adoption
        make_playable(media / name, seconds=9 if name == names[1] else seconds)
    assert steno.sweep(repo, limit=2) == 2               # real timings -> a real pace
    # Mid-file, exactly as the sweep writes it while transcribe-media runs. And a file
    # set aside after three failures, beside the macOS "._" twin the Catalog must hide.
    state = steno.load_state(repo)
    state["processing"] = {"path": str(media / names[2]), "since": time.time() - 180}
    state["failed"] = {str(media / p): {"count": 3, "error": "engine returned no segments",
                                        "at": time.time() - 3600}
                       for p in ("2026-08-01 10-00-00.mkv", "._2026-08-01 10-00-00.mkv")}
    steno.save_state(state, repo)
    # A swept record as the voice pass and earlier reviews leave it: two lines a person
    # named, one nobody did, then voice V1 (lines 3 and 5, suggested Doe, Jane), voice V2
    # (line 4) and a crosstalk line (6). The media is real (9 s), so its lines play.
    record = steno.record_path(repo, steno.machine_id(), media / names[1])
    data = json.loads(record.read_text(encoding="utf-8"))
    human = {"source": "human", "score": None}
    data["segments"] = [
        {"start": 0.0, "end": 0.6, "text": " The budget is due Friday.",
         "speaker": {"name": "Doe, Jane", **human}},
        {"start": 0.6, "end": 1.2, "text": " Budgets again?",
         "speaker": {"name": "Roe, Rick", **human}},
        {"start": 1.2, "end": 2.0, "text": " Nobody knows who said this."},
        {"start": 2.0, "end": 4.0, "text": " We should ship the draft.", "voice_group": "V1"},
        {"start": 4.0, "end": 6.0, "text": " I can take the slides.", "voice_group": "V2"},
        {"start": 6.0, "end": 7.5, "text": " Sounds right to me.", "voice_group": "V1"},
        {"start": 7.5, "end": 9.0, "text": " Who is on next week?", "voice_group": "V2",
         "voice_alone": True}]
    data["voice_groups"] = {
        "V1": {"segments": 2, "seconds": 3.5, "clips": [3, 5],
               "suggestion": {"name": "Doe, Jane", "score": 0.8, "margin": 0.3}},
        "V2": {"segments": 1, "seconds": 2.0, "clips": [4],
               "on_screen": {"name": "Poe, Pat", "frames": 5, "agree": 4}}}
    data["voice_pass"] = {"groups": 2}
    # The screen went black partway through, as capture.assess reads such a recording.
    data["capture"] = {"remote": "ok", "video": "partial", "checked": "2026-09-02T10:00:00+00:00",
                       "remote_silent": 0.0, "video_black": 0.47}
    record.write_text(json.dumps(data), encoding="utf-8")
    steno.commit(repo, [record], "voices: fixture groups")
    # The other machine's records: listed and searchable here, but its media is only
    # reachable through a media_hosts entry this config does not have.
    # One had its call audio and screen off; the other predates capture checks.
    off = {"remote": "silent", "video": "black", "checked": "2026-08-30T15:00:00+00:00",
            "remote_silent": 1.0, "video_black": 1.0}
    for name, media_state, verdict in (("2026-08-30 14-00-00.mkv", "present", off),
                                       ("2025-01-15 08-00-00.mkv", "absent", None)):
        other = steno.records_dir(repo) / "pc-desktop" / "G" / "raw" / f"{name}.json"
        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_text(json.dumps({       # one content, twice: a move not consolidated
            "text": " the PC budget review", "language": "en", "media": media_state,
            "sha256": "c0ffee" * 10 + "1234",
            "segments": [{"start": 3.0, "end": 5.5, "text": " The PC budget review starts now."}],
            **({"capture": verdict} if verdict else {}),
        }), encoding="utf-8")
    other = steno.publish_progress(repo, "pc-desktop", 400, 6600)
    steno.commit(repo, [other], "progress: pc-desktop 400 done, 6600 queued")
    (repo / "web").mkdir()
    (repo / "web" / "dist").symlink_to(HERE.parent / "web" / "dist")
    return repo


def hold_passes(release):
    """Make a voice pass wait until the browser suite creates `release`, then finish having
    written nothing: long enough to see the page while a job runs, without DiariZen."""
    def gated_pass(repo, record, **_):
        while not release.exists():
            time.sleep(0.05)
        release.unlink()
        return {"record": record, "groups": 0, "suggested": [], "alone": 0, "commit": None}
    actions.voice_pass = gated_pass


def main():
    # A review commit enrols through the embedding model; here it must never load one
    # (slow, machine-dependent), so enrolment defers as `model-unavailable`.
    speakers.MODEL = Path("/nonexistent/steno-test-model.onnx")
    with tempfile.TemporaryDirectory(prefix="steno-ui-") as tmp:
        repo = build(tmp)
        hold_passes(Path(tmp) / "release-pass")
        fake_bin = Path(tmp) / "bin"
        fake_bin.mkdir()
        (fake_bin / "ssh").write_text("#!/bin/sh\necho 'ssh: connect to host: Operation timed out' >&2\n"
                                      "exit 255\n", encoding="utf-8")
        (fake_bin / "ssh").chmod(0o755)
        os.environ["PATH"] = f"{fake_bin}{os.pathsep}{os.environ['PATH']}"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}/"
        server = uvicorn.Server(uvicorn.Config(create_app(repo), host="127.0.0.1",
                                               port=port, log_level="warning"))

        def announce():
            while not server.started:
                time.sleep(0.05)
            urllib.request.urlopen(url + "api/gears").close()
            print(json.dumps({"url": url, "repo": str(repo)}), flush=True)

        threading.Thread(target=announce, daemon=True).start()
        try:
            server.run()
        except KeyboardInterrupt:     # how the browser suite stops it
            pass
        # uv passes the suite's SIGINT on as well: a second one must not cut the temp
        # repo's deletion short.
        signal.signal(signal.SIGINT, signal.SIG_IGN)


if __name__ == "__main__":
    main()
