"""The HTTP API: each route returns what its CLI command's --json prints, and the
parity mapping between routes and CLI commands cannot drift.

Same temp repos as test_cli (real git, real ffmpeg, fake transcriber), driven through
FastAPI's TestClient. `steno ui` itself runs as a real subprocess on a real port.
"""

import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
STENO = HERE.parent
sys.path.insert(0, str(STENO))

import steno  # noqa: E402
from steno.api import create_app  # noqa: E402
from stenocli import cli  # noqa: E402
from test_cli import run_json, write_record  # noqa: E402
from test_sweep import build_repo  # noqa: E402


def client(repo):
    return TestClient(create_app(repo), base_url="http://127.0.0.1")


# --- each route is its CLI command's --json -------------------------------------


@pytest.mark.parametrize("path,argv", [
    ("/api/status", ["status"]),
    ("/api/progress", ["progress"]),
    ("/api/recent", ["recent"]),
    ("/api/recent?limit=1", ["recent", "-n", "1"]),
    ("/api/absent", ["absent"]),
    ("/api/duplicates", ["duplicates"]),
    ("/api/log", ["log"]),
    ("/api/log?limit=1", ["log", "-n", "1"]),
    ("/api/gears", ["gear"]),
])
def test_a_read_route_returns_what_the_cli_json_prints(swept, capsys, path, argv):
    """GIVEN a repo with a record, an absent one, a duplicate and a named line
    WHEN a read route is fetched
    THEN it equals the CLI's --json for that command"""
    repo, _ = swept
    write_record(repo, "mac/x.mkv.json", text="gone", sha256="aa", media="absent")
    write_record(repo, "pc/G/x.mkv.json", sha256="aa", media="present")
    write_record(repo, "mac/home/x/call.mkv.json", media="present",
                 segments=[{"start": 0, "end": 1, "text": "hi",
                            "speaker": {"name": "Doe, Jane", "source": "human", "score": None}}])
    got = client(repo).get(path)
    assert got.status_code == 200, got.text
    assert got.json() == run_json(repo, capsys, *argv)


def test_the_progress_route_never_writes_to_git(swept):
    """GIVEN numbers the CLI would publish
    WHEN a screen polls /api/progress
    THEN nothing is written or committed: the sweep and the CLI publish, the UI reads"""
    repo, _ = swept
    data = steno.data_root(repo)
    published = data / steno.PROGRESS_DIR
    before = (subprocess.run(["git", "-C", str(data), "rev-parse", "HEAD"],
                             capture_output=True, text=True, check=True).stdout,
              sorted(p.read_text() for p in published.glob("*.json")))
    write_record(repo, f"{steno.machine_id()}/extra.mkv.json")  # the live count moves
    for _ in range(3):
        assert client(repo).get("/api/progress").status_code == 200
    after = (subprocess.run(["git", "-C", str(data), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=True).stdout,
             sorted(p.read_text() for p in published.glob("*.json")))
    assert after == before


def test_render_by_media_path_or_record_and_why_not(swept, capsys):
    """GIVEN one transcribed and one queued recording
    WHEN each is rendered by media path, absolute record and relative record
    THEN the transcript is what the CLI prints, whichever address
    THEN a queued, unwatched or escaping address is a 404 saying which
    THEN an unknown format is a 422"""
    repo, media = swept
    api = client(repo)
    code = cli.main(["render", str(media / "a.mp4"), "--format", "srt"], repo)
    assert code == 0
    expected = capsys.readouterr().out

    by_media = api.get("/api/render", params={"record": str(media / "a.mp4"), "format": "srt"})
    assert (by_media.status_code, by_media.text) == (200, expected)

    record = steno.record_path(repo, steno.machine_id(), media / "a.mp4")
    relative = record.relative_to(steno.records_dir(repo))
    for address in (str(record), str(relative)):
        got = api.get("/api/render", params={"record": address, "format": "srt"})
        assert (got.status_code, got.text) == (200, expected)

    queued = api.get("/api/render", params={"record": str(media / "b.mp4")})
    assert (queued.status_code, queued.json()["detail"]) == (404, {"status": "queued"})
    outside = api.get("/api/render", params={"record": "/etc/passwd"})
    assert outside.json()["detail"] == {"status": "not-watched"}
    escape = api.get("/api/render", params={"record": "../config/x.json"})
    assert escape.json()["detail"] == {"status": "no-such-record"}
    assert api.get("/api/render", params={"record": str(record), "format": "doc"}
                   ).status_code == 422


def test_a_gear_put_sets_one_stage_in_the_file_the_sweep_reads(tmp_path):
    """GIVEN every stage in turbo
    WHEN steno's page PUTs transcribe off, then a stage or gear that does not exist
    THEN only transcribe changes, in the file the sweep reads; the bad ones are refused 422
    THEN the API's stage and gear names are the library's"""
    repo = build_repo(tmp_path, [])
    api = client(repo)
    got = api.put("/api/gears", headers=OWN, json={"stage": "transcribe", "gear": "off"})
    assert [s["gear"] for s in got.json()] == ["off", "turbo", "turbo", "turbo"]
    assert steno.gears(repo) == {**dict.fromkeys(steno.STAGES, "turbo"), "transcribe": "off"}
    for bad in ({"stage": "everything", "gear": "off"}, {"stage": "transcribe", "gear": "fast"}):
        assert api.put("/api/gears", headers=OWN, json=bad).status_code == 422
    from typing import get_args
    from steno.api import Gear, StageName
    assert (get_args(StageName), get_args(Gear)) == (steno.STAGES, steno.GEARS)


def test_only_localhost_host_headers_are_served(tmp_path):
    """GIVEN a request whose Host is evil.example (DNS rebinding onto 127.0.0.1)
    WHEN it reaches the API
    THEN it is refused 400"""
    repo = build_repo(tmp_path, [])
    foreign = TestClient(create_app(repo), base_url="http://evil.example")
    assert foreign.get("/api/gears").status_code == 400


def test_web_dist_is_served_at_root_only_when_built(tmp_path):
    """GIVEN no web/dist, then a built one
    WHEN / is fetched
    THEN it is 404, then the built page
    THEN /api routes still answer"""
    repo = build_repo(tmp_path, [])
    assert client(repo).get("/").status_code == 404
    dist = repo / "web" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<h1>steno</h1>", encoding="utf-8")
    page = client(repo).get("/")
    assert page.status_code == 200 and "<h1>steno</h1>" in page.text
    assert client(repo).get("/api/gears").status_code == 200    # routes still win


def test_openapi_documents_typed_responses_and_the_cli_mapping(tmp_path):
    """GIVEN the app
    WHEN its OpenAPI document is read
    THEN /api/status names its CLI command and a typed response schema"""
    spec = client(build_repo(tmp_path, [])).get("/openapi.json").json()
    status = spec["paths"]["/api/status"]["get"]
    assert status["x-cli"] == "status"
    assert status["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Status"}


# --- parity ----------------------------------------------------------------------


def listed(name):
    lines = (STENO / name).read_text(encoding="utf-8").splitlines()
    return [ln.split()[0] for ln in lines if ln.strip() and not ln.startswith("#")]


def cli_commands():
    sub = next(a for a in cli.build_parser()._actions if a.dest == "command")
    return set(sub.choices)  # type: ignore[arg-type]


def routed(repo):
    """CLI command -> its routes, from each route's declared x-cli."""
    out = {}
    for route in create_app(repo).routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/"):
            extra = getattr(route, "openapi_extra", None) or {}
            assert "x-cli" in extra, f"{path} declares no CLI command (x-cli)"
            out.setdefault(extra["x-cli"], []).append(path)
    return out


def web_calls():
    """Every /api path the front end's own source names (not the generated types)."""
    sources = [p for p in (STENO / "web" / "src").glob("*.ts*")
               if p.name != "api.gen.ts" and ".test." not in p.name]
    assert sources, "web/src has no sources to read"
    return {m for p in sources for m in re.findall(r"/api/[\w/-]*\w", p.read_text("utf-8"))}


def test_routes_and_cli_commands_map_both_ways(tmp_path):
    """GIVEN the parser's commands and each route's declared x-cli
    WHEN they are compared
    THEN every route names a real CLI command
    THEN no cli-only.txt command has a route, and each gives a reason
    THEN nothing is listed that is not a command, or listed twice"""
    commands, routes = cli_commands(), routed(build_repo(tmp_path, []))
    gaps, cli_only = listed("ui-gaps.txt"), listed("cli-only.txt")
    assert len(commands) >= 20, "the parser walk has stopped finding subcommands"

    assert sorted(set(routes) - commands) == [], "routes naming no CLI command"
    assert sorted(set(cli_only) & set(routes)) == [], "cli-only.txt commands have routes"
    assert sorted((set(gaps) | set(cli_only)) - commands) == [], "listed but not a command"
    assert len(gaps + cli_only) == len(set(gaps) | set(cli_only)), "listed twice"
    unexplained = [ln for ln in (STENO / "cli-only.txt").read_text("utf-8").splitlines()
                   if ln.strip() and not ln.startswith("#") and len(ln.split(None, 1)) < 2]
    assert unexplained == [], "cli-only.txt lines need a reason after the command"


def test_ui_gaps_is_exactly_the_commands_no_screen_calls(tmp_path):
    """GIVEN the /api paths web/src names, and each route's CLI command
    WHEN the commands no screen reaches (and not cli-only) are derived
    THEN ui-gaps.txt lists exactly those: a newly wired screen must delete its line, a
    new command must be wired or listed"""
    routes, calls = routed(build_repo(tmp_path, [])), web_calls()
    assert "/api/status" in calls, "the web/src scan has stopped finding calls"
    reached = {command for command, paths in routes.items() if set(paths) & calls}
    expected = cli_commands() - reached - set(listed("cli-only.txt"))
    gaps = set(listed("ui-gaps.txt"))
    assert sorted(gaps - expected) == [], "a screen calls these now: delete them from ui-gaps.txt"
    assert sorted(expected - gaps) == [], \
        "no screen calls these: wire one up, list them in ui-gaps.txt, or argue for cli-only.txt"


def test_ui_gaps_never_outgrows_its_pinned_baseline():
    """GIVEN the baseline count pinned in ui-gaps.txt's header
    WHEN the listed gaps are counted
    THEN there are exactly that many: growing means a new CLI-only feature slipped in,
    and shrinking means the pin should be lowered so it cannot grow back"""
    header = (STENO / "ui-gaps.txt").read_text("utf-8")
    pinned = re.search(r"^# baseline: (\d+)", header, re.MULTILINE)
    assert pinned, "ui-gaps.txt lost its '# baseline: N' line"
    count, baseline = len(listed("ui-gaps.txt")), int(pinned.group(1))
    assert count <= baseline, (f"ui-gaps.txt grew to {count} past its baseline of {baseline}: "
                               "give the new command a screen, or argue it into cli-only.txt")
    assert count == baseline, f"ui-gaps.txt shrank to {count}: lower its baseline to match"


# --- steno ui, as a process -----------------------------------------------------


def launch(repo, *argv, prelude=""):
    code = (f"import sys; sys.path.insert(0, {str(HERE)!r}); {prelude}"
            "from pathlib import Path; from stenocli import cli; "
            f"sys.exit(cli.main({list(argv)!r}, Path({str(repo)!r})))")
    return subprocess.Popen([sys.executable, "-c", code], cwd=STENO,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_steno_ui_serves_the_api_on_localhost(tmp_path):
    """GIVEN a free port
    WHEN `steno ui --no-open` runs as a real process
    THEN the API answers on 127.0.0.1 at that port"""
    repo = build_repo(tmp_path, [])
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = launch(repo, "ui", "--no-open", "--port", str(port))
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/gears") as r:
                    assert json.load(r)[0] == {"stage": "transcribe", "gear": "turbo",
                                               "enabled": True}
                break
            except OSError:
                assert server.poll() is None, server.communicate()
                assert time.monotonic() < deadline, "steno ui never answered"
                time.sleep(0.2)
    finally:
        server.send_signal(2)      # SIGINT: uvicorn shuts down cleanly, coverage saves
        server.communicate(timeout=20)


def test_steno_ui_without_the_extra_says_how_to_install(tmp_path):
    """GIVEN a python where fastapi cannot be imported
    WHEN `steno ui` runs
    THEN it exits 2 naming the install command"""
    repo = build_repo(tmp_path, [])
    # A real ImportError: None in sys.modules makes `import fastapi` fail.
    proc = launch(repo, "ui", "--no-open", prelude="sys.modules['fastapi'] = None; ")
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 2 and "uv sync --extra ui" in err


def test_the_daemon_sweeps_without_the_ui_or_speaker_extras(swept):
    """GIVEN a python where no extra can be imported (the system python launchd uses)
    WHEN `steno sweep` runs
    THEN it exits 0
    THEN the queued recording is transcribed"""
    repo, media = swept
    masked = ("fastapi", "starlette", "pydantic", "uvicorn", "numpy", "sherpa_onnx")
    proc = launch(repo, "sweep", prelude=f"sys.modules.update(dict.fromkeys({masked!r})); ")
    _, err = proc.communicate(timeout=60)
    assert proc.returncode == 0, err
    assert steno.record_path(repo, steno.machine_id(), media / "b.mp4").is_file()


# --- only steno's own page may write ------------------------------------------------------

OWN = {"Origin": "http://127.0.0.1", "Sec-Fetch-Site": "same-origin", "X-Steno": "1"}


TRANSCRIBE_OFF = {"stage": "transcribe", "gear": "off"}


def writes(repo):
    routes = [(getattr(r, "methods", None) or (), getattr(r, "path", ""))
              for r in create_app(repo).routes]
    return sorted((method, path) for methods, path in routes for method in methods
                  if path.startswith("/api/") and method not in ("GET", "HEAD"))


@pytest.mark.parametrize("forged", [
    {"Origin": "http://evil.example", "X-Steno": "1"},
    {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site", "X-Steno": "1"},
    {"Sec-Fetch-Site": "same-site", "X-Steno": "1"},
    {"Origin": "http://127.0.0.1", "Sec-Fetch-Site": "same-origin"},     # no X-Steno
    {},                                                                    # no X-Steno
])
def test_every_write_route_refuses_a_request_steno_page_did_not_make(tmp_path, monkeypatch,
                                                                    forged):
    """GIVEN any route that writes
    WHEN a request arrives cross-origin or without the X-Steno header
    THEN it is refused 403
    THEN no gear changed: the route never ran"""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "review"))
    repo = build_repo(tmp_path, [])
    api = client(repo)
    routes = writes(repo)
    assert len(routes) >= 6, "the route walk has stopped finding write routes"
    for method, path in routes:
        got = api.request(method, path, headers=forged, json=TRANSCRIBE_OFF)
        assert got.status_code == 403, (method, path, got.text)
    assert steno.gear("transcribe", repo) == "turbo", "a refused PUT /api/gears still set it"


def test_steno_own_page_may_write(tmp_path, monkeypatch):
    """GIVEN steno's own page's headers, or a non-browser client with X-Steno
    WHEN each write route is called
    THEN none is refused 403"""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "review"))
    repo = build_repo(tmp_path, [])
    api = client(repo)
    for method, path in writes(repo):
        got = api.request(method, path, headers=OWN, json=TRANSCRIBE_OFF)
        assert got.status_code != 403, (method, path, got.text)
    local = api.put("/api/gears", headers={"X-Steno": "1"}, json=TRANSCRIBE_OFF)
    assert local.status_code == 200, "a non-browser client with the header is refused"


def test_a_clip_is_refused_to_another_site(swept):
    """GIVEN a cross-site fetch (an <audio src> on any page)
    WHEN it asks for a clip
    THEN it is refused 403"""
    repo, media = swept
    got = client(repo).get("/api/clip", headers={"Sec-Fetch-Site": "cross-site"},
                           params={"record": str(media / "a.mp4"), "start": 0, "end": 1})
    assert got.status_code == 403


def test_a_clip_is_refused_to_another_origin_from_a_browser_without_fetch_metadata(swept):
    """GIVEN an older browser that sends Origin but no Sec-Fetch-Site
    WHEN another site's page asks for a clip
    THEN it is refused 403
    THEN the same request from steno's own origin is served"""
    repo, media = swept
    params = {"record": str(media / "a.mp4"), "start": 0, "end": 1}
    api = client(repo)
    assert api.get("/api/clip", headers={"Origin": "http://evil.example"},
                   params=params).status_code == 403
    assert api.get("/api/clip", headers={"Origin": "http://127.0.0.1"},
                   params=params).status_code == 200


# --- nothing outside records/ ------------------------------------------------------------


@pytest.mark.parametrize("route,extra", [
    ("/api/render", {}), ("/api/transcript", {}), ("/api/clip", {"start": 0, "end": 1})])
@pytest.mark.parametrize("address", [
    "../config/example.json", "../../../../etc/x.json", "/etc/x.json",
    "mac/../../config/example.json"])
def test_no_route_reads_a_json_outside_records(swept, route, extra, address):
    """GIVEN a real .json beside records/ (the config)
    WHEN any record route is asked for it by a path out of records/
    THEN it is not found"""
    repo, _ = swept
    got = client(repo).get(route, params={"record": address, **extra})
    assert got.status_code == 404, got.text


@pytest.mark.parametrize("address", ["\x00.json", "a\x00.mp4", "records/\x00/x.json"])
def test_a_nul_in_a_record_address_is_not_found_on_every_record_route(swept, tmp_path,
                                                                      monkeypatch, address):
    """GIVEN a record address holding a NUL byte
    WHEN any route that takes a record or a segment id is asked for it
    THEN it is not found, never a server error"""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "review"))
    repo, _ = swept
    api = TestClient(create_app(repo), base_url="http://127.0.0.1",
                     raise_server_exceptions=False)
    got = [api.get(route, params={"record": address, **extra}).status_code
           for route, extra in (("/api/render", {}), ("/api/transcript", {}),
                                ("/api/clip", {"start": 0, "end": 1}),
                                ("/api/review/names", {}))]
    got.append(api.post("/api/review/actions", headers=OWN,
                        json={"item": f"{address}#0", "action": "confirm"}).status_code)
    assert got == [404] * 5


# --- bounded input ---------------------------------------------------------------------------


@pytest.mark.parametrize("path,params", [
    ("/api/search", {"q": "x" * 501}),
    ("/api/search", {"q": " ".join(["w"] * 21)}),
    ("/api/recordings", {"since": "yesterday"}),
    ("/api/recordings", {"until": "2026-9-1"}),
    ("/api/recent", {"limit": 1001}),
    ("/api/log", {"limit": 1001}),
])
def test_oversized_or_malformed_queries_are_422(tmp_path, path, params):
    """GIVEN an oversized search or a malformed date
    WHEN it is sent
    THEN it is a 422"""
    assert client(build_repo(tmp_path, [])).get(path, params=params).status_code == 422


def test_review_names_and_items_are_bounded(tmp_path, monkeypatch):
    """GIVEN a 201-character name, a 2001-character item id or a queue of 1001 items
    WHEN it is posted as a review action or start
    THEN it is a 422"""
    monkeypatch.setenv("STENO_REVIEW_DIR", str(tmp_path / "review"))
    api = client(build_repo(tmp_path, []))
    for body in ({"item": "1", "action": "rename", "name": "n" * 201},
                 {"item": "i" * 2001, "action": "confirm"}):
        assert api.post("/api/review/actions", headers=OWN, json=body).status_code == 422
    assert api.post("/api/review", headers=OWN, json={"limit": 1001}).status_code == 422


# --- power ----------------------------------------------------------------------------------


@pytest.mark.parametrize("out,power", [
    ("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=25559139)\t80%; "
     "discharging; 4:34 remaining present: true\n",
     {"battery": True, "charging": False, "percent": 80}),
    ("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t82%; charging; 1:02 "
     "remaining present: true\n", {"battery": True, "charging": True, "percent": 82}),
    ("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 "
     "remaining present: true\n", {"battery": True, "charging": False, "percent": 100}),
    ("Now drawing from 'AC Power'\n", {"battery": False, "charging": None, "percent": None}),
])
def test_pmset_output_reads_as_battery_charging_and_percent(out, power):
    """GIVEN pmset's output on battery, charging, charged, or with no battery
    WHEN it is read
    THEN battery, charging and percent come out as shown"""
    assert steno.state.pmset_power(out) == power


def test_status_reports_this_machines_power(swept):
    """GIVEN this machine
    WHEN /api/status is fetched
    THEN power carries battery, charging and percent, all null without a battery"""
    repo, _ = swept
    power = client(repo).get("/api/status").json()["power"]
    assert set(power) == {"battery", "charging", "percent"}
    assert power["battery"] or power == {"battery": False, "charging": None, "percent": None}


def test_a_speaker_command_without_the_extra_says_how_to_install(swept):
    """GIVEN no numpy or sherpa importable
    WHEN the voice pass runs
    THEN it exits 2 naming `uv sync --extra speakers` instead of a traceback"""
    repo, media = swept
    proc = launch(repo, "voices", str(media / "a.mp4"),
                  prelude="sys.modules.update(numpy=None, sherpa_onnx=None); ")
    _, err = proc.communicate(timeout=120)
    assert proc.returncode == 2 and "uv sync --extra speakers" in err, err
