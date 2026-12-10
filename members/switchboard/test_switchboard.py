#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["websockets"]
# ///
"""The rules, no network. Run: ./test_switchboard.py"""
import http.client, os, sys, tempfile, threading, time
import switchboard as sb
real_to_operator, real_start_watching = sb.to_operator, sb.start_watching
real_transcribe = sb.transcribe

USHER = {"pane_id": "w:1", "label": "", "terminal_title_stripped": "Usher in retinue stage 2", "cwd": "/x/retinue", "name": "Usher in retinue stage 2"}
MINE = {"pane_id": "w:2", "label": "", "terminal_title_stripped": "Timeline legend", "cwd": "/x/timeline-studio", "name": "Timeline legend", "focused": True}
OP = {"pane_id": "w:3", "label": "operator", "terminal_title_stripped": "x", "cwd": "/", "name": "operator"}
ALL = [USHER, MINE, OP]
sure_new = lambda *a: ("new_chat", 0.95)
unsure = lambda *a: ("new_chat", 0.56)

assert sb.decide("New chat, what's the weather?", ALL, unsure)[1:3] == ("new", "what's the weather?")
assert sb.decide("new session", ALL, unsure)[1:3] == ("new", "new session")  # nothing after it: keep the words
assert sb.decide("Tell usher to commit", ALL, unsure)[:2] == ("rule", USHER)
assert sb.decide("ask the usher session about it", ALL, unsure)[1] == USHER
assert sb.decide("Tell timeline to stop", ALL, unsure)[1] == MINE  # the session on screen is a target like any other
assert sb.decide("Tell Bob hello", ALL, unsure)[0] == "operator"  # no such session
assert sb.decide("Population of Canada?", ALL, sure_new)[:2] == ("d1", "new")
assert sb.decide("Is the job done?", ALL, lambda *a: ("w:1", 0.92))[:2] == ("d1", USHER)
assert sb.decide("Is the job done?", ALL, lambda *a: ("w:1", 0.89))[0] == "operator"  # below the cutoff, even if right
assert sb.decide("Is it?", ALL, lambda *a: ("gone", 0.99))[0] == "operator"  # a pick that isn't open
assert sb.decide("Ship it", ALL, lambda *a: (None, 0))[0] == "operator"  # model down

long = "Sentence one is here. " * 60
parts = sb.split(long)
assert len(parts) > 1 and all(len(p) <= sb.PART for p in parts) and all(p.endswith(".") for p in parts)
assert " ".join(parts) == long.strip()  # nothing lost
assert all(len(p) <= sb.PART for p in sb.split("x" * 1500)) and "".join(sb.split("x" * 1500)) == "x" * 1500
assert sb.split("short") == ["short"] and sb.split("") == []

assert all(sb.within_limit(100.0) for _ in range(sb.MAX_PER_MINUTE)) and not sb.within_limit(100.0)
assert sb.within_limit(170.0)  # the minute passed
sb.recent.clear()

# What you haven't read comes back once.
sb.LATEST = os.path.join(tempfile.mkdtemp(), "latest.json")
sb.STATE = os.path.dirname(sb.LATEST)
assert sb.take_latest() == {}
sb.remember("Usher", "done", "w:1")
assert sb.take_latest() == {"from": "Usher", "text": "done", "pane": "w:1"} and sb.take_latest() == {}

# Replies follow the tag, and a closed tab falls to the Operator.
assert sb.row_info({"agent_status": "idle", "tokens": {"ctx_y": "429k", "cache_exp": "-36m"}}) == "idle · 429k · cold"
assert sb.row_info({"agent_status": "working", "tokens": {"ctx_r": "556k", "cache_ok": "56m"}, "focused": True}) == "on screen · 556k · 56m"
assert sb.row_info({"agent_status": "idle", "tokens": {"cache_warn": "9m"}}) == "idle · 9m"
assert sb.row_info({"agent_status": "idle"}) == "idle"
with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
    for role, c in (("user", "first"), ("assistant", [{"type": "text", "text": "reply"}, {"type": "tool_use"}]), ("user", "<system-reminder>x"), ("user", "second"), ("assistant", [{"type": "tool_use"}])):
        f.write(sb.json.dumps({"type": role, "message": {"content": c}}) + "\n")
assert sb.conversation(f.name) == [("You", "first"), ("Claude", "reply"), ("You", "second")]
keep = sb.local_sessions, sb.transcript
sb.local_sessions, sb.transcript = lambda: [{"pane_id": "w:1", "name": "Usher"}], lambda a: f.name
c = sb.chat("w:1")
assert c["from"] == "Usher" and c["text"].startswith("You: second\n\nClaude: reply")  # newest first
assert sb.chat("gone")["text"] == "That session is gone."
sb.local_sessions, sb.transcript = keep

real_herdr, real_sessions = sb.herdr, sb.sessions
sb.herdr = lambda *a: {"workspaces": [{"label": "voice", "workspace_id": "v"}]}
sb.sessions = lambda: [
    {**USHER, "workspace_id": "w", "agent_status": "working"},
    {**MINE, "workspace_id": "w", "agent_status": "working"},
    {**OP, "workspace_id": "v", "agent_status": "idle"},
    {"pane_id": "v:1", "label": "x", "name": "Voice idle", "cwd": "/a/b", "workspace_id": "v", "agent_status": "idle"},
    {"pane_id": "v:2", "label": "y", "name": "Voice busy", "cwd": "", "workspace_id": "v", "agent_status": "working"},
]
rows = sb.session_list()
assert [r["pane"] for r in rows] == ["v:2", "v:1", "w:1", "w:2"]  # voice first, busiest first, Operator has its own row
assert rows[3]["status"] == "on screen" and rows[1]["where"] == "b" and rows[0]["where"] == "~"
sb.transcript = lambda x: "t"
sb.messages = lambda p, role: [("1", "Fix the login page"), ("2", "later")]
real_list = sb.sessions
sb.sessions = lambda: [{"pane_id": "v:3", "label": "", "name": "Claude Code", "cwd": "/a", "workspace_id": "v", "agent_status": "idle"}]
assert sb.session_list()[0]["name"] == "Fix the login page"
sb.sessions = real_list
sb.herdr = real_herdr

sent = []
sb.sessions = lambda: [USHER, MINE]
real_send_to, sb.send_to = sb.send_to, lambda a, t: sent.append(("send", a["pane_id"], t))
sb.to_operator = lambda t, s=None, live=None: sent.append(("op", t))
real_notify = sb.notify
sb.notify = lambda title, t, p: sent.append(("notify", p, t))
sb.log = lambda **k: None
sb.on_reply({"tag": f"{sb.TAG}|w:1|ab", "reply_text": "and Mexico?"})
sb.on_reply({"tag": f"{sb.TAG}|w:2|ab", "reply_text": "hi"})
sb.on_reply({"tag": f"{sb.TAG}|w:9|ab", "reply_text": "hi", "message": "old answer"})
sb.on_reply({"tag": "someone-else", "reply_text": "hi"})
sb.on_reply({"tag": f"{sb.TAG}|w:1|ab"})
assert sent[0] == ("send", "w:1", "and Mexico?")
assert sent[1] == ("send", "w:2", "hi")  # the session on screen too
assert sent[2][0] == "op" and "old answer" in sent[2][1] and len(sent) == 3
assert sb.reply_to("w:1", "go") == "Sent to Usher in retinue stage 2" and sent[3] == ("send", "w:1", "go")
assert sb.reply_to("w:2", "go").startswith("Sent") and sent[4] == ("send", "w:2", "go")
assert sb.reply_to("w:9", "go", "old").startswith("Tab closed") and sent[5][0] == "op"

# The door refuses without the secret, before anything runs.
ran = []
sb.handle = lambda t: ran.append(t) or "ok"
sb.CONFIG = tempfile.mkdtemp()
with open(os.path.join(sb.CONFIG, "secret"), "w") as f:
    f.write("right\n")
server = sb.ThreadingHTTPServer(("127.0.0.1", 0), sb.Door)
threading.Thread(target=server.serve_forever, daemon=True).start()
def post(body, token, path="/voice"):
    c = http.client.HTTPConnection("127.0.0.1", server.server_port)
    c.request("POST", path, body, {"Authorization": f"Bearer {token}"} if token else {})
    return c.getresponse().status
assert post('{"text":"x"}', "wrong") == 401 and post('{"text":"x"}', None) == 401 and not ran
assert post('{"text":"hi"}', "right") == 200 and ran == ["hi"]
for bad in ("nope", "{}", '{"text":""}', '{"text":5}', "[]"):
    assert post(bad, "right") == 400, bad
assert post('{"text":"x"}', "right", "/other") == 400
sb.remember("Usher", "done", "w:1")
assert post("", "wrong", "/latest") == 401 and post("", "right", "/latest") == 200

# While the app waits for an answer, it gets it instead of a notification; once it stops asking, they resume.
sb.notify = real_notify
sb.split = lambda text: (_ for _ in ()).throw(AssertionError("sent a notification"))
assert sb.app_waiting_at == 0 and post("", "right", "/latest") == 200 and sb.app_waiting_at == 0
assert post("waiting", "right", "/latest") == 200 and sb.app_waiting_at > 0
sb.notify("Usher", "held", "w:1")
assert sb.take_latest()["text"] == "held"
sb.app_waiting_at = 0
try:
    sb.notify("Usher", "pushed", "w:1")
    raise SystemExit("should have sent a notification")
except AssertionError:
    pass
sb.transcribe = lambda pcm: ran.append(("audio", pcm)) or "heard"
assert post(b"pcm", "wrong", "/audio") == 401 and post(b"pcm", "right", "/audio") == 200
assert ran[-1] == ("audio", b"pcm") and len(ran) == 2  # transcribing never routes anything

hour = 3600
assert sb.operator_stale({**OP, "agent_status": "idle"}, 0, hour)  # 60 minutes untouched
assert not sb.operator_stale({**OP, "agent_status": "idle"}, 0, 50 * 60)  # 50: still in use
assert not sb.operator_stale({**OP, "agent_status": "working"}, 0, hour)  # mid-job
sb.watching.add(OP["pane_id"])
assert not sb.operator_stale({**OP, "agent_status": "done"}, 0, hour)  # an answer is still on its way to the watch
sb.watching.discard(OP["pane_id"])

# A woken Operator that is never used has no transcript: it closes after the same idle time, counted from when it opened (or was first seen).
closed_tabs, keep_idle = [], (sb.local_sessions, sb.transcript, sb.herdr, sb.log)
IDLE_OP = {**OP, "pane_id": "w:8", "tab_id": "t8", "agent_status": "idle"}
sb.local_sessions, sb.transcript, sb.herdr, sb.log = lambda: [IDLE_OP, USHER], lambda agent: None, lambda *a, **k: closed_tabs.append(a), lambda **k: None
sb.opening["w:8"] = 10_000.0
sb.close_idle_operators(10_000.0 + sb.OPERATOR_IDLE - 60)
assert closed_tabs == []  # 54 minutes: still fresh
sb.close_idle_operators(10_000.0 + sb.OPERATOR_IDLE + 60)
assert closed_tabs == [("tab", "close", "t8")]  # 56 minutes, never used (and the other session is left alone)
closed_tabs.clear(); sb.opening.clear()  # switchboard restarted: it is first seen now
sb.close_idle_operators(20_000.0)
sb.close_idle_operators(20_000.0 + sb.OPERATOR_IDLE - 60)
assert closed_tabs == []
sb.close_idle_operators(20_000.0 + sb.OPERATOR_IDLE + 60)
assert closed_tabs == [("tab", "close", "t8")]
closed_tabs.clear(); sb.opening.clear(); sb.watching.add("w:8")
sb.close_idle_operators(30_000.0); sb.close_idle_operators(30_000.0 + sb.OPERATOR_IDLE + 60)
assert closed_tabs == []  # one with an answer still being waited for stays
sb.watching.discard("w:8")
sb.local_sessions, sb.transcript, sb.herdr, sb.log = keep_idle

polls, sent, keep = [], [], (sb.local_sessions, sb.last_answer, sb.notify, sb.time.sleep)
NEW = {**OP, "pane_id": "w:9", "agent_status": "idle", "name": "Operator"}
sb.local_sessions = lambda: polls.append(1) or ([] if len(polls) < 3 else [NEW])  # the new tab isn't listed for the first polls
sb.last_answer, sb.notify, sb.time.sleep = lambda a: ("said", "the answer"), lambda n, t, p: sent.append(t), lambda s: None
sb.watch("w:9", None)
sb.local_sessions, sb.last_answer, sb.notify, sb.time.sleep = keep
assert sent == ["the answer"]  # a tab that shows up late still gets its answer sent

import array
quiet, loud = array.array("h", [0, 20] * 8000).tobytes(), array.array("h", [3000, -3000] * 800).tobytes()  # 1 s, 0.1 s
lv = sb.levels(quiet + loud * 10)  # 1 s of near-silence, then 1 s of speech
assert lv["floor"] == 14 and lv["p90"] == 3000 and lv["speech_share"] == 0.5, lv
# From the PC: the Mac's sessions come over ssh, carry "mac:", and stay listed, greyed, while it sleeps.
calls, mac_up = [], [True]
def fake_remote(*args, text=""):
    calls.append((args, text))
    if not mac_up[0]:
        raise sb.Asleep()
    return [{"pane_id": "w:5", "label": "", "name": "Steno", "cwd": "/x/steno", "agent_status": "idle", "first": "a", "latest": "b", "answer": ["u1", "hi"], "voice": False}] if args[0] == "sessions" else None
sb.sessions, sb.send_to, sb.start_watching = real_sessions, real_send_to, lambda *a: None
keep = sb.PEER, sb.remote, sb.local_sessions
sb.PEER, sb.remote, sb.local_sessions = "workmac", fake_remote, lambda: []
mac = sb.sessions()
assert [m["pane_id"] for m in mac] == ["mac:w:5"] and mac[0]["machine"] == "Mac" and sb.last_answer(mac[0]) == ("u1", "hi")
assert sb.asked(mac[0]) == ("a", "b")
sb.send_to(mac[0], 'say "hi"; rm -rf ~')
assert calls[-1] == (("prompt", "w:5"), 'say "hi"; rm -rf ~')  # the words go on stdin, never in the command
mac_up[0] = False
asleep = sb.sessions()
assert asleep[0]["asleep"] and asleep[0]["agent_status"] == "asleep" and sb.session("mac:w:5")["asleep"]
try:
    sb.send_to(asleep[0], "x")
    raise SystemExit("sent to a sleeping Mac")
except sb.Asleep:
    pass
sb.herdr = lambda *a: {"workspaces": []}
row = sb.session_list()[0]
assert row["asleep"] and row["info"] == "Mac asleep" and row["machine"] == "Mac"
assert sb.chat("mac:w:5")["text"] == "The Mac is asleep."
sb.herdr = real_herdr
sb.PEER, sb.remote, sb.local_sessions = keep
try:
    sb.remote("prompt", "w:1; reboot")
    raise SystemExit("a pane id that isn't one reached ssh")
except AssertionError:
    pass

# History: every transcription, marked sent when the same words then went somewhere.
with open(os.path.join(sb.STATE, "log.jsonl"), "w") as f:
    for e in ({"event": "audio", "text": "kept back"}, {"event": "audio", "text": "go ahead"}, {"event": "route", "target": "operator", "text": "go ahead"}, {"error": "x"}):
        f.write(sb.json.dumps({"at": "t", **e}) + "\n")
h = sb.history()
assert [(x["text"], x["sent"]) for x in h] == [("go ahead", True), ("kept back", False)] and h[0]["to"] == "operator"

# The prompt a new tab gets has this machine's paths, and no placeholder left.
prompt = open(sb.system_prompt("operator-prompt.md"), encoding="utf-8").read()
assert "{" + "MEMO}" not in prompt and "{" + "SWITCHBOARD}" not in prompt and sb.MEMO in prompt and sb.ME in prompt

# --- photos and videos ---
# GIVEN a place for media, WHEN a file comes up in pieces, THEN it's whole, whatever the signal does to the pieces.
import shutil, time as clock
sb.MEDIA, sb.PRIVATE = tempfile.mkdtemp(), tempfile.mkdtemp()
ID, ID2 = "a" * 32, "b" * 32
def piece(fid, offset, size, body, token="right", path="/media"):
    c = http.client.HTTPConnection("127.0.0.1", server.server_port)
    c.request("POST", path, body, {"Authorization": f"Bearer {token}", "X-Media-Id": fid, "X-Media-Offset": str(offset), "X-Media-Size": str(size)})
    r = c.getresponse()
    return r.status, r.read().decode()
assert piece(ID, 0, 6, b"abc", token="wrong")[0] == 401 and not os.listdir(sb.MEDIA) and not os.listdir(sb.PRIVATE)  # nothing is written without the secret
assert piece(ID, 0, 6, b"abc") == (200, '{"have": 3}')
assert piece(ID, 0, 6, b"abc") == (200, '{"have": 3}')  # the answer was lost and the piece came again: not doubled
assert piece(ID, 5, 6, b"f") == (200, '{"have": 3}')  # a gap: told where to carry on
assert piece(ID, 3, 6, b"defg")[0] == 400  # past the size it said
for bad in ("../../x", "A" * 32, "a" * 31, ""):
    assert piece(bad, 0, 3, b"abc")[0] == 400, bad  # an id never names a path
assert piece(ID2, 0, sb.MAX_MEDIA + 1, b"x")[0] == 413
real_free, sb.shutil.disk_usage = shutil.disk_usage, lambda p: type("U", (), {"free": sb.MIN_FREE + 2})
assert piece(ID2, 0, 3, b"abc")[0] == 507  # the drive is nearly full
sb.shutil.disk_usage = real_free
sb.MIN_FREE = 0
assert piece(ID, 0, 6, b"x" * (sb.MAX_PIECE + 1))[0] == 400

# WHEN it isn't all there yet, THEN nothing is sent.
sb.to_operator = lambda t, s=None, live=None: sent.append(("op", t))
picks = []
sb.sessions, sb.picked = (lambda: [USHER]), (lambda *a: picks.append(a))
sb.handle = lambda t: sent.append(("handle", t)) or "Sent"
def voice(**body):
    sb.recent.clear()  # the limit is tested above
    c = http.client.HTTPConnection("127.0.0.1", server.server_port)
    c.request("POST", "/voice", sb.json.dumps(body), {"Authorization": "Bearer right"})
    r = c.getresponse()
    return r.status, r.read().decode()
sent.clear()
PEAS = {"id": ID, "size": 6, "name": "Frozen peas.JPG"}
assert voice(text="log these", media=[PEAS]) == (200, "Files not all here, not sent") and not sent
assert piece(ID, 3, 6, b"def") == (200, '{"have": 6}')

# WHEN it's sent without naming anyone, THEN it goes to the Operator with the words and the file's path, and the file has its name.
assert voice(text="log these", media=[PEAS]) == (200, "Sent to Operator")
assert not picks  # nobody chose by hand, so it isn't d1 tuning data
assert len(sent) == 1 and sent[0][0] == "op" and sent[0][1].startswith("log these [Files on the ")
path = sent[0][1].split(": ", 1)[1].rstrip("]")
assert path.endswith("-Frozen-peas.jpg") and open(path, "rb").read() == b"abcdef" and "\\" not in path
# WHEN the send failed after that and you press Send again, THEN the same file is found.
assert voice(text="again", media=[PEAS])[1] == "Sent to Operator" and path in sent[1][1]
# WHEN there are no words, THEN the files go alone.
assert voice(media=[PEAS])[1] == "Sent to Operator" and sent[2][1].startswith("[Files on the ")
assert voice(text="hi", to="operator", media=[PEAS])[1] == "Sent to Operator" and path in sent[3][1]
sb.send_to = lambda a, t: sent.append(("send", a["pane_id"], t))
assert voice(text="look", reply_to="w:1", media=[PEAS])[1].startswith("Sent to Usher") and sent[4][1] == "w:1" and path in sent[4][2]
for bad in ([{"id": "../x", "size": 1, "name": "x"}], [{"id": ID}], "x", [PEAS] * 51, [{**PEAS, "size": "6"}]):
    assert voice(text="x", media=bad)[0] == 400, bad
assert voice(text="x", media=[{**PEAS, "size": sb.MAX_MEDIA}, {**PEAS, "id": ID2, "size": 1}]) == (200, "Over 1 GB, not sent")
assert voice(media=[]) [0] == 400 and len(sent) == 5
# A name can't climb out of the folder or forge the message.
assert sb.safe_name("../../etc/pass\\wd].mp4") == "wd.mp4" and sb.safe_name("") == "file" and sb.safe_name(".." ) == "file"
assert len(sb.safe_name("x" * 300 + ".mp4")) <= 64 and sb.safe_name("x" * 300 + ".mp4").endswith(".mp4")

# WHEN you remove one before sending, or never send it, THEN it's gone; a sent one is kept forever.
assert piece(ID2, 0, 3, b"abc")[0] == 200 and piece(ID2, 0, 0, b"", path="/media/remove")[0] == 200 and not sb.glob.glob(os.path.join(sb.PRIVATE, "incoming", "*"))
assert piece(ID, 0, 0, b"", path="/media/remove")[0] == 200 and os.path.exists(path)
piece(ID2, 0, 3, b"abc")
old = clock.time() - 2 * 86400
os.utime(os.path.join(sb.PRIVATE, "incoming", ID2 + ".part"), (old, old)); os.utime(path, (old, old))
sb.drop_unsent()
assert not os.listdir(os.path.join(sb.PRIVATE, "incoming")) and os.path.exists(path)
assert "incoming" not in os.listdir(sb.MEDIA)  # nothing waits where the NAS copies it

# WHEN you type instead of talking, THEN History shows it, and a line break can't submit half a message.
logged = []
sb.log = lambda **e: logged.append(e)
assert voice(text="two\nlines", typed=True)[0] == 200 and sent[-1] == ("handle", "two lines")
assert {"event": "typed", "text": "two lines"} in logged
assert voice(text="two\nlines")[0] == 200 and sent[-1] == ("handle", "two\nlines")  # the Operator's tell keeps its lines
logged.clear()
assert voice(text="spoken")[0] == 200 and not any(e.get("event") == "typed" for e in logged)  # the watch and the Operator's tell say nothing new
with open(os.path.join(sb.STATE, "log.jsonl"), "w") as f:
    for e in ({"event": "typed", "text": "typed this"}, {"event": "route", "target": "operator", "text": "typed this"},
              {"event": "audio", "text": "log these"}, {"event": "route", "target": "operator", "text": "log these [Files on the PC: D:/x.jpg]"},
              {"event": "typed", "text": "(files only)"}, {"event": "route", "target": "operator", "text": "[Files on the PC: D:/x.jpg]"},
              {"event": "route", "target": "w:1", "text": "what the Operator told a session"}):
        f.write(sb.json.dumps({"at": "t", **e}) + "\n")
assert [(x["text"], x["sent"]) for x in sb.history()] == [("(files only)", True), ("log these", True), ("typed this", True)]

told = open(sb.system_prompt("voice-prompt.md"), encoding="utf-8").read()
assert "{" + "SWITCHBOARD}" not in told and f'{sb.ME} done "' in told and "read-video-locally" in told and "--private" in told

# --- private files ---
import private_media
# The setting that keeps a session from opening them, in the one spelling Claude Code obeys on each machine (tested 2026-11-24:
# "Read(//C:/...)" is silently ignored on Windows).
assert private_media.deny("D:/concierge-private") == "Read(//d/concierge-private/**)"
assert private_media.deny("C:\\data\\p\\") == "Read(//c/data/p/**)"
assert private_media.deny("/home/x/p") == "Read(//home/x/p/**)"
private_media.CONFIG, private_media.STATE = tempfile.mkdtemp(), tempfile.mkdtemp()
assert private_media.folder() == private_media.DEFAULT
with open(os.path.join(private_media.CONFIG, "private-folder"), "w") as f:
    f.write("D:\\hidden\\\n")
assert private_media.folder() == "D:/hidden"
with open(private_media.settings_file()) as f:
    assert sb.json.load(f) == {"permissions": {"deny": ["Read(//d/hidden/**)"]}}
ran_in = []
real_tab = sb.new_tab, sb.herdr
sb.new_tab, sb.herdr = lambda *a: "v:9", lambda *a, **k: ran_in.append(a) or {}
sb.ready = lambda p: None
sb.open_tab("operator", "hi", "operator-prompt.md")
assert "--settings" in ran_in[0][3] and private_media.settings_file() in ran_in[0][3]  # every tab switchboard opens
sb.new_tab, sb.herdr = real_tab
# GIVEN the picture-copying hook is installed, THEN its ignore file names the private folder once, whatever it held, and follows a moved folder; with no hook installed nothing is written.
hook = tempfile.mkdtemp()
private_media.IGNORE = os.path.join(hook, "ttyimgspool", "ignore")
assert private_media.keep_ignored() is False and not os.path.exists(os.path.dirname(private_media.IGNORE))  # no hook here
os.makedirs(os.path.dirname(private_media.IGNORE))
assert private_media.keep_ignored() is True and private_media.keep_ignored() is False
assert open(private_media.IGNORE).read().splitlines()[-1] == "D:/hidden"
with open(private_media.IGNORE, "w") as f:
    f.write("# mine\nC:/elsewhere")  # no final newline
assert private_media.keep_ignored() is True
assert open(private_media.IGNORE).read().splitlines()[0:2] == ["# mine", "C:/elsewhere"] and open(private_media.IGNORE).read().count("D:/hidden") == 1

IDS = iter(f"{n:032x}" for n in range(1, 99))
def upload(body=b"secret"):
    fid = next(IDS)
    assert piece(fid, 0, len(body), body)[0] == 200
    return {"id": fid, "size": len(body), "name": "doc.jpg"}
panes = []
sb.to_operator = lambda t, s=None, live=None: sent.append(("op", t)) or "v:1"
sb.new_chat = lambda t: sent.append(("new", t)) or "v:2"
VOICE_TAB = {"pane_id": "v:1", "label": "operator", "name": "Operator", "workspace_id": "v", "agent_status": "idle"}
sb.voice_id, sb.local_sessions = lambda: "v", lambda: [{**USHER, "workspace_id": "w"}, VOICE_TAB]
sb.sessions = lambda *a: sb.local_sessions()
sent.clear()
# GIVEN one private photo and one not, WHEN they're sent, THEN only the other one is kept, and the message says which is private.
P, K = upload(), upload(b"keep me")
assert voice(text="what's this", media=[{**P, "private": True}, K])[1] == "Sent to Operator"
text = sent[0][1]
kept = text.split("[Files on the ")[1].split(": ", 1)[1].split("]")[0]
hidden = text.split("[Private files on the ")[1].split(": ", 1)[1].split("]")[0]
assert kept.startswith(sb.MEDIA.replace("\\", "/")) and hidden.startswith(sb.PRIVATE.replace("\\", "/")) and os.path.exists(kept) and os.path.exists(hidden)
assert sb.words(text) == "what's this"
assert not sb.glob.glob(os.path.join(sb.MEDIA, "**", "*" + P["id"] + "*"), recursive=True)
# WHEN it's for a session without the setting, or the Mac, THEN it isn't sent, AND nothing is moved or kept.
Q = upload()
for to in ({"reply_to": "w:1"}, {"to": "w:1"}, {"reply_to": "mac:w:1"}):
    n = len(sent)
    assert voice(text="x", media=[{**Q, "private": True}], **to)[1] == "Private: Operator or New chat only, not sent" and len(sent) == n, to
assert os.path.exists(sb.part(Q["id"]))
assert voice(text="x", media=[{**Q, "private": "yes"}])[0] == 400
# The Operator's own tab, replied to, and a new chat are fine.
assert voice(text="and?", reply_to="v:1", media=[{**Q, "private": True}])[1].startswith("Sent to Operator")
assert voice(text="x", to="new", media=[{**upload(), "private": True}])[1] == "Sent" and sent[-1][0] == "new"
# GIVEN a request from Live with a picture, WHEN it is uploaded and sent to the Operator as Live does, THEN the picture is private by default (only in the private folder, with the message tagged for its cards), and a kept one goes where kept uploads go.
lives = []
sb.to_operator = lambda t, s=None, live=None: lives.append((t, live)) or "v:1"
LP, LK = upload(b"private pixels"), upload(b"kept pixels")
assert voice(text="Add this.", to="operator", live=["c1"], media=[{**LP, "private": True}])[1] == "Sent to Operator"
assert lives[0][1] == ["c1"] and "[Private files on the" in lives[0][0] and "[Files on the" not in lives[0][0]
assert not sb.glob.glob(os.path.join(sb.MEDIA, "*", LP["id"] + "-*")) and sb.glob.glob(os.path.join(sb.PRIVATE, "*", LP["id"] + "-*"))
assert voice(text="Add that.", to="operator", live=["c2"], media=[{**LK, "private": False}])[1] == "Sent to Operator"
assert "[Files on the" in lives[1][0] and sb.glob.glob(os.path.join(sb.MEDIA, "*", LK["id"] + "-*")) and not sb.glob.glob(os.path.join(sb.PRIVATE, "*", LK["id"] + "-*"))
sb.to_operator = lambda t, s=None, live=None: sent.append(("op", t)) or "v:1"
# WHEN a send failed and you change your mind about the lock, THEN the file goes where it should now be.
R = upload()
sb.to_operator = lambda t, s=None, live=None: (_ for _ in ()).throw(sb.Asleep())
assert voice(media=[{**R, "private": True}])[1] == "Mac asleep, not sent"
sb.to_operator = lambda t, s=None, live=None: sent.append(("op", t)) or "v:1"
assert voice(media=[R])[1] == "Sent to Operator" and "[Files on" in sent[-1][1] and not sb.glob.glob(os.path.join(sb.PRIVATE, "*", R["id"] + "-*"))
assert voice(media=[{**R, "private": True}])[1] == "Sent to Operator" and not sb.glob.glob(os.path.join(sb.MEDIA, "*", R["id"] + "-*"))

# --- deleting them ---
H = 3600
where = os.path.dirname(hidden)
seen_at = {}
sb.transcript = lambda a: seen_at.get(a["pane_id"]) and "t-" + a["pane_id"]
real_mtime = os.path.getmtime
sb.os.path.getmtime = lambda p: seen_at[p[2:]] if str(p).startswith("t-") else real_mtime(p)
start = clock.time()
logged.clear()
open(os.path.join(where, "still.jpg"), "w").close()  # a still taken from it
sb.sweep_private(start + 1 * H)
assert os.path.exists(hidden)
seen_at["v:1"] = start + 1.5 * H  # its session did something
sb.sweep_private(start + 2.5 * H)
assert os.path.exists(hidden)  # 1 hour since
sb.sweep_private(start + 3.6 * H)
assert not os.path.exists(where) and os.path.exists(kept)  # 2 hours since: gone, with its still; the other file is kept
assert any(e.get("event") == "private deleted" and e["id"] == os.path.basename(where) for e in logged)
S1 = upload(); voice(media=[{**S1, "private": True}])
busy = start
for h in range(1, 30):  # a session that never rests
    seen_at["v:1"] = start + h * H
    sb.sweep_private(start + h * H)
    if not sb.glob.glob(os.path.join(sb.PRIVATE, "*", S1["id"] + "-*")):
        break
assert h in (24, 25), h  # a day at most
S2 = upload(); voice(media=[{**S2, "private": True}])
seen_at["v:1"] = start + 1.5 * H
sb.sweep_private(start + 1.6 * H)
sb.local_sessions = lambda: []  # its tab closed, as the Operator's does after 55 minutes: what it did still counts
sb.sweep_private(start + 3 * H)
assert sb.glob.glob(os.path.join(sb.PRIVATE, "*", S2["id"] + "-*"))
sb.sweep_private(start + 3.6 * H)
assert not sb.glob.glob(os.path.join(sb.PRIVATE, "*", S2["id"] + "-*"))
# Moved but never sent: a day. And what isn't ours is never touched, whatever folder the setting names.
S3 = upload()
sb.take_files([{**S3, "private": True}])
os.makedirs(os.path.join(sb.PRIVATE, "my own folder")); open(os.path.join(sb.PRIVATE, "notes.txt"), "w").close()
sb.sweep_private(start + 23 * H)
assert sb.glob.glob(os.path.join(sb.PRIVATE, "*", S3["id"] + "-*"))
sb.sweep_private(start + 25 * H)
assert not sb.glob.glob(os.path.join(sb.PRIVATE, "*", S3["id"] + "-*"))
assert os.path.exists(os.path.join(sb.PRIVATE, "my own folder")) and os.path.exists(os.path.join(sb.PRIVATE, "notes.txt"))
# The Operator says it's done with one: only that one, and nothing outside the folder.
A, B = upload(), upload()
pa, pb = (sb.take_files([{**m, "private": True}])[1][0] for m in (A, B))
outside = os.path.join(tempfile.mkdtemp(), "a" * 32); os.makedirs(outside)
for bad in (outside, sb.PRIVATE, os.path.join(sb.PRIVATE, "notes.txt"), os.path.join(sb.PRIVATE, "incoming"), os.path.join(os.path.dirname(pa), "..", ".."), "/"):
    assert not sb.done(bad), bad
assert os.path.exists(outside) and os.path.exists(pa)
assert sb.done(pa) and not os.path.exists(os.path.dirname(pa)) and os.path.exists(pb)
# A file that can't be deleted right now is tried again, and not called deleted.
logged.clear()
real_rm, sb.shutil.rmtree = sb.shutil.rmtree, lambda p: (_ for _ in ()).throw(PermissionError("open"))
sb.sweep_private(clock.time() + 25 * H)
assert os.path.exists(pb) and not any(e.get("event") == "private deleted" for e in logged) and any("error" in e for e in logged)
sb.shutil.rmtree = real_rm
sb.sweep_private(clock.time() + 25 * H)
assert not os.path.exists(pb)
sb.os.path.getmtime = real_mtime
# History says what was private, and when it went.
ONE = "c" * 32
with open(os.path.join(sb.STATE, "log.jsonl"), "w") as f:
    for e in ({"event": "audio", "text": "look"}, {"event": "route", "target": "operator", "text": f"look [Files on the PC: D:/k.jpg] [Private files on the PC: D:/p/{ONE}/a-x.jpg, D:/p/{ONE}/b-y.mp4]"},
              {"event": "typed", "text": "still here"}, {"event": "route", "target": "operator", "text": f"still here [Private files on the PC: D:/p/{'d' * 32}/a-x.jpg]"},
              {"event": "private deleted", "id": ONE, "at": "2026-11-24T23:52:00-0600"}):
        f.write(sb.json.dumps({"at": "t", **e}) + "\n")
assert [(x["text"], x.get("private"), x.get("deleted")) for x in sb.history()] == [("still here", 1, None), ("look", 2, "2026-11-24T23:52:00-0600")]
print("ok")

# --- questions from Live: the Operator's answer goes back to Live, and a notification goes only when no phone was there ---
told, notified = [], []  # what live.py would be sent, and what went to Home Assistant
class FakeLive(sb.BaseHTTPRequestHandler):
    def do_POST(self):
        body = sb.json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = self.headers.get("Authorization") == "Bearer right" and self.path == "/live/answer"
        told.append(body)
        out = sb.json.dumps({"shown": FakeLive.shown}).encode()
        self.send_response(200 if ok else 401); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass
fake_live = sb.ThreadingHTTPServer(("127.0.0.1", 0), FakeLive)
threading.Thread(target=fake_live.serve_forever, daemon=True).start()
sb.LIVE = f"http://127.0.0.1:{fake_live.server_port}"
sb.notify = lambda title, t, p: notified.append((title, t, p))
logged = []
sb.log = lambda **k: logged.append(k)

# GIVEN three questions from Live at once and no Operator open, THEN one Operator is opened, all three go to it, each is noted for its card, and d1 is never asked.
opened, firsts, watched, listed = [], [], [], []
real = sb.local_sessions, sb.open_tab, sb.first_message, sb.watch, sb.d1
def open_tab(label, text, system, *flags):
    time.sleep(0.2)  # long enough for the others to look and find none
    opened.append(text); listed.append(1)
    return "v:7"
sb.local_sessions = lambda: []  # herdr lists the new tab as a Claude agent only seconds later, so it is never listed here
sb.open_tab = open_tab
sb.first_message = lambda pane, text: firsts.append((pane, text))
sb.watch = lambda pane, seen: watched.append(pane)
sb.d1 = lambda *a: (_ for _ in ()).throw(AssertionError("d1 was asked about a message to the Operator"))
sb.to_operator, sb.start_watching = real_to_operator, real_start_watching
replies = []
def ask(text, live):
    sb.recent.clear()
    c = http.client.HTTPConnection("127.0.0.1", server.server_port)
    c.request("POST", "/voice", sb.json.dumps({"text": text, "to": "operator", "live": live}), {"Authorization": "Bearer right"})
    r = c.getresponse(); replies.append((r.status, r.read().decode()))
threads = [threading.Thread(target=ask, args=(f"question {i}", [f"c{i}"])) for i in range(3)]
for t in threads: t.start()
for t in threads: t.join()
time.sleep(0.3)
assert replies == [(200, "Sent to Operator")] * 3, replies
assert len(opened) == 1 and len(firsts) == 2  # one tab; the other two wait to be typed into it
assert sorted(sum((ids for ids, _ in sb.live_asks["v:7"]), [])) == ["c0", "c1", "c2"] and len(sb.live_asks["v:7"]) == 3
assert watched == ["v:7"] and sb.watching == {"v:7"}  # one watcher; the others extend it
assert [e["cards"] for e in logged if e.get("event") == "live ask"] and not any(e.get("event") == "route" and e.get("lane") == "d1" for e in logged)
sb.watching.clear(); sb.again.clear(); sb.live_asks.clear(); opening_snapshot = dict(sb.opening)
# WHEN the Operator is listed by then, THEN the next one goes to it and no second is opened.
sb.local_sessions = lambda: [{**OP, "pane_id": "v:7"}]
sb.send_to = lambda agent, text, live=None: sb.start_watching(agent["pane_id"], None, live) or agent["pane_id"]
assert sb.to_operator("another", None, ["c9"]) == "v:7" and len(opened) == 1 and [ids for ids, _ in sb.live_asks["v:7"]] == [["c9"]]
sb.watching.clear(); sb.again.clear(); sb.live_asks.clear(); sb.opening.clear()
# WHEN a phone opens Live, THEN an Operator is opened with nothing sent to it if none is open or opening, and nothing happens if one is.
opened.clear(); firsts.clear(); sb.opening.clear(); sb.local_sessions = lambda: []
assert sb.wake_operator() is True and opened == [None] and firsts == [] and "v:7" in sb.opening
assert sb.wake_operator() is False and opened == [None]  # it is opening
sb.opening.clear(); sb.local_sessions = lambda: [{**OP, "pane_id": "v:7"}]
assert sb.wake_operator() is False and opened == [None]  # it is open
# a request that comes while the woken tab is still opening goes into it, and no second is opened
sb.opening.clear(); sb.local_sessions = lambda: []
sb.wake_operator()
assert sb.to_operator("first request", None, ["c11"]) == "v:7" and len(opened) == 2 and firsts == [("v:7", "first request")]
sb.watching.clear(); sb.again.clear(); sb.live_asks.clear(); sb.opening.clear()
# the door: the secret is needed, and it answers at once while the tab opens
assert post("", "wrong", "/operator/wake") == 401 and len(opened) == 2
assert post("", "right", "/operator/wake") == 200
for _ in range(50):
    if len(opened) == 3: break
    time.sleep(0.05)
assert len(opened) == 3 and opened[-1] is None
sb.opening.clear()
# WHEN an Operator was opened long ago and has since closed, THEN a fresh one is opened.
sb.local_sessions = lambda: []
sb.opening["v:old"] = time.time() - sb.OPENING_S - 1
n_opened = len(opened)
assert sb.to_operator("later", None, ["c10"]) == "v:7" and len(opened) == n_opened + 1
sb.watching.clear(); sb.again.clear(); sb.live_asks.clear(); sb.opening.clear()
sb.local_sessions, sb.open_tab, sb.first_message, sb.watch, sb.d1 = real
sb.to_operator = lambda t, s=None, live=None: sent.append(("op", t)) or "v:7"

# A reply answers every Live message sent before its turn ended, and not one sent after.
def groups(*g, at=None): sb.live_asks["v:7"] = [(list(x), (at or [0] * len(g))[i]) for i, x in enumerate(g)]
FakeLive.shown = True
groups(["r1", "r2"], ["r3"], at=[10, 20])
sb.answer_out("Operator", "First.", "v:7", before=15)
assert told[-1] == {"ids": ["r1", "r2"], "text": "First.", "failed": False} and sb.live_asks == {"v:7": [(["r3"], 20)]} and not notified
sb.answer_out("Operator", "Second.", "v:7")
assert told[-1]["ids"] == ["r3"] and "v:7" not in sb.live_asks and not notified
groups(["r1"], ["r2"])
sb.answer_out("Operator", "Both in one reply.", "v:7")  # the Operator answered two in one go
assert told[-1]["ids"] == ["r1", "r2"] and not sb.live_asks
assert [e["to"] for e in logged if e.get("event") == "live answer"] == ["live"] * 3 and logged[-1]["cards"] == ["r1", "r2"]
# WHEN no phone is there, THEN Live keeps it for the card and the notification goes out once, as it always did.
FakeLive.shown = False; notified.clear(); logged.clear()
groups(["r3"])
sb.answer_out("Operator", "Seven tins.", "v:7")
assert told[-1]["ids"] == ["r3"] and notified == [("Operator", "Seven tins.", "v:7")] and logged[-1]["to"] == "notification"
# WHEN nothing was asked from Live, THEN Live isn't called.
n = len(told)
sb.answer_out("Operator", "Sent to Usher.", "v:7")
assert len(told) == n and notified[-1][1] == "Sent to Usher."
# WHEN live.py is down or refuses the secret, THEN the notification is the way it gets there.
groups(["r4"])
sb.LIVE = "http://127.0.0.1:1"
sb.answer_out("Operator", "Lost.", "v:7")
assert notified[-1][1] == "Lost."
sb.LIVE = f"http://127.0.0.1:{fake_live.server_port}"
real_read = sb.read
sb.read = lambda name: "wrong"
groups(["r5"]); FakeLive.shown = True
sb.answer_out("Operator", "Refused.", "v:7")
assert notified[-1][1] == "Refused."
sb.read = real_read
# WHEN the Operator never answers, THEN every waiting card is told so (shown as a failure, not said aloud).
groups(["r6"], ["r7"])
sb.last_reply.pop("v:7", None)
sb.fail_asks("v:7", "The Operator didn't answer.")
assert told[-1] == {"ids": ["r6", "r7"], "text": "The Operator didn't answer.", "failed": True} and not sb.live_asks
# On the Mac there is no Live.
sb.LIVE = ""
groups(["r8"])
sb.answer_out("Operator", "Mac.", "v:7")
assert notified[-1][1] == "Mac."

# The real session of 2026-11-26: five messages to a busy Operator at 07:17:48, 07:19:01, 07:19:15, 07:19:30 and 07:19:42, one reply seen at 07:21:32.
# It answered all five, and every card is told so: none is told "didn't answer".
SENDS = {0: "c0", 73: "c1", 87: "c2", 102: "c3", 114: "c4"}  # seconds after 07:17:48
def session_run(sends, reply_at, ends):
    """watch() on a fake clock: each message in `sends` arrives when its time does, the Operator works until `reply_at` and is then idle with its reply."""
    now, due = [5000.0], dict(sends)
    def sleep(s):
        now[0] += s
        for at in [a for a in due if a <= now[0] - 5000]:
            sb.start_watching("v:7", None, [due.pop(at)])  # the pane is being watched, so this only adds the message
        if now[0] - 5000 > ends:
            raise SystemExit("the watcher never ended")
    real = sb.session, sb.last_answer, sb.time.sleep, sb.time.time
    sb.session = lambda pane: {"pane_id": pane, "name": "Operator", "agent_status": "working" if now[0] - 5000 < reply_at else "idle"}
    sb.last_answer, sb.time.sleep, sb.time.time = lambda agent: ("u1", "Added three. Two held for barcode mismatches."), sleep, lambda: now[0]
    told.clear(); notified.clear(); logged.clear()
    try:
        sb.live_asks.clear(); sb.again.clear(); sb.last_reply.clear(); sb.watching.add("v:7")
        sb.start_watching("v:7", None, [due.pop(0)])
        sb.watch("v:7", None)
    finally:
        sb.session, sb.last_answer, sb.time.sleep, sb.time.time = real
        sb.watching.discard("v:7")
FakeLive.shown = True
sb.LIVE = f"http://127.0.0.1:{fake_live.server_port}"
session_run(SENDS, 224, 400)
assert [(t["ids"], t["failed"]) for t in told] == [(["c0", "c1", "c2", "c3", "c4"], False)] and not notified
assert [e["to"] for e in logged if e.get("event") == "live answer"] == ["live"] and not sb.live_asks
# WHEN one was sent a second before the reply, THEN it may have missed that turn: it waits, and gets the same reply if no other comes, not "didn't answer".
session_run({0: "c0", 222: "c1"}, 224, 400)
assert [(t["ids"], t["failed"]) for t in told] == [(["c0"], False), (["c1"], False)] and told[0]["text"] == told[1]["text"]
assert [e["to"] for e in logged if e.get("event") == "live answer"] == ["live", "live: late"]
# WHEN one was sent after the reply and nothing answered it, THEN it is told so.
session_run({0: "c0", 230: "c1"}, 224, 400)
assert [(t["ids"], t["failed"]) for t in told] == [(["c0"], False), (["c1"], True)]
print("ok live")

# --- dictation: Live's ear when it answers, the per-recording transcriber when it doesn't ---
asked = []
class FakeEar(sb.BaseHTTPRequestHandler):
    def do_POST(self):
        asked.append((self.path, self.headers.get("Authorization"), self.rfile.read(int(self.headers["Content-Length"]))))
        time.sleep(FakeEar.delay)
        status = FakeEar.status if asked[-1][1] == "Bearer right" else 401
        out = sb.json.dumps({"text": "from the ear", "ms": 40, "pieces": 1} if status == 200 else {"error": "busy", "busy": True}).encode()
        self.send_response(status); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass
fake_ear = sb.ThreadingHTTPServer(("127.0.0.1", 0), FakeEar)
threading.Thread(target=fake_ear.serve_forever, daemon=True).start()
here = os.path.join(tempfile.mkdtemp(), "here.py")  # stands in for transcribe.py: writes the words next to the wav and prints where
with open(here, "w") as f:
    f.write("import sys, os\nt = sys.argv[1] + '.txt'\nopen(t, 'w').write('from here  ' + str(os.path.getsize(sys.argv[1])))\nprint(t)\n")
sb.TRANSCRIBE, sb.TRANSCRIBE_ENV = [sys.executable, here], {}
logged.clear()
FakeEar.status, FakeEar.delay = 200, 0
sb.LIVE = f"http://127.0.0.1:{fake_ear.server_port}"
# GIVEN Live's ear is up, THEN the audio goes to it as it is, with the secret, and nothing is started here
assert real_transcribe(b"\1\0" * 8) == "from the ear" and asked == [("/live/transcribe", "Bearer right", b"\1\0" * 8)] and not logged
# WHEN it is busy (503), refuses the secret (401), is down, or answers too slowly, THEN the recording is transcribed here, and the reason is logged
FakeEar.status = 503
assert real_transcribe(b"\1\0" * 8) == "from here 60" and "503" in logged[-1]["error"]
FakeEar.status, sb.read = 200, lambda name: "wrong"
assert real_transcribe(b"\1\0" * 8) == "from here 60" and "401" in logged[-1]["error"]
sb.read = real_read
sb.LIVE = "http://127.0.0.1:1"
assert real_transcribe(b"\1\0" * 8) == "from here 60" and len(logged) == 3
sb.LIVE = f"http://127.0.0.1:{fake_ear.server_port}"
FakeEar.delay, sb.EAR_TIMEOUT = 1.0, 0.3
assert real_transcribe(b"\1\0" * 8) == "from here 60" and len(logged) == 4
sb.EAR_TIMEOUT = 30
# On the Mac there is no Live, so no call is made.
sb.LIVE, n = "", len(asked)
assert real_transcribe(b"\1\0" * 8) == "from here 60" and len(asked) == n
print("ok ear")

# Labels for pantry: a stripped claude -p reads the photo; only Hy-Vee and Aldi own brands get web search, on their own site.
import json, label, subprocess
assert label.store("075450556407") == ("Hy-Vee", "hy-vee.com") and label.store("0075450556407") == ("Hy-Vee", "hy-vee.com")
assert label.store("4061461038618")[0] == "Aldi" and label.store("4061463980601")[0] == "Aldi"
assert label.store("016000120259") is None and label.store("03431801") is None
cmd = label.command("/t/label.jpg", "016000120259")
for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--system-prompt"):
    assert flag in cmd, flag
assert cmd[cmd.index("--setting-sources") + 1] == "" and cmd[cmd.index("--tools") + 1] == "Read" and "/t/label.jpg" in cmd[2]
assert label.command("/t/l.jpg", "4061461038618")[label.command("/t/l.jpg", "4061461038618").index("--tools") + 1] == "Read,WebSearch"
assert "aldi.us" in label.command("/t/l.jpg", "4061461038618")[2]
seen = {}
def fake_claude(args, cwd, **kw):
    path = os.path.join(cwd, "label.jpg")
    seen.update(photo=open(path, "rb").read(), path=path, args=args)
    return subprocess.CompletedProcess(args, 0, json.dumps({"is_error": False, "structured_output": {
        "name": "Corn Puffs", "brand": "Hy-Vee", "size": "6 oz", "piecesPerPack": 1, "kind": "cupboard", "extra": 1}}), "")
assert label.read_label(b"jpg", "075450556407", fake_claude) == {"name": "Corn Puffs", "brand": "Hy-Vee", "size": "6 oz", "piecesPerPack": 1, "kind": "cupboard"}
assert seen["photo"] == b"jpg" and not os.path.exists(seen["path"])  # the photo is gone once it's read
for out in ("", "not json", json.dumps({"is_error": True, "structured_output": {}}), json.dumps({"result": "no"})):
    try:
        label.read_label(b"jpg", "075450556407", lambda a, cwd, **kw: subprocess.CompletedProcess(a, 1, out, "boom"))
        raise SystemExit(f"should have failed on {out!r}")
    except OSError:
        pass
try:
    label.read_label(b"jpg", "../../x", fake_claude)
    raise SystemExit("read a non-barcode")
except ValueError:
    pass

# The door: /label takes only its own secret, and only a barcode and a photo.
def label_post(body, token, code="075450556407"):
    c = http.client.HTTPConnection("127.0.0.1", server.server_port)
    c.request("POST", "/label", body, {**({"Authorization": f"Bearer {token}"} if token else {}), "X-Barcode": code})
    r = c.getresponse()
    return r.status, r.read().decode()
real_read_label, read_calls = label.read_label, []
label.read_label = lambda jpg, code: read_calls.append((jpg, code)) or {"name": "Corn Puffs", "brand": "Hy-Vee", "size": "", "piecesPerPack": 1, "kind": "cupboard"}
sb.recent.clear()
assert label_post(b"jpg", "right")[0] == 401  # no label-secret file yet: nobody, not even the main secret
with open(os.path.join(sb.CONFIG, "label-secret"), "w") as f:
    f.write("labels\n")
assert label_post(b"jpg", "right")[0] == 401 and label_post(b"jpg", None)[0] == 401 and not read_calls
assert post('{"text":"x"}', "labels") == 401  # and its secret opens nothing else
assert label_post(b"jpg", "labels", "abc")[0] == 400 and label_post(b"", "labels")[0] == 400 and not read_calls
status, body = label_post(b"jpg", "labels")
assert status == 200 and json.loads(body)["name"] == "Corn Puffs" and read_calls == [(b"jpg", "075450556407")]
label.read_label = lambda jpg, code: (_ for _ in ()).throw(OSError("claude took too long"))
assert label_post(b"jpg", "labels")[0] == 502
label.read_label = real_read_label
print("ok label")
