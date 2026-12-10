#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["websockets", "paramiko; sys_platform == 'win32'"]
# ///
"""Carries dictated text from the Pebble to Claude Code sessions, and their answers back. See README.md."""
import asyncio, collections, glob, hmac, json, os, re, shlex, shutil, subprocess, sys, tempfile, threading, time, urllib.request, uuid, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "shared"))
import label  # noqa: E402
from config import need  # noqa: E402
import private_media  # noqa: E402
from herdr_session import conversation, herdr, messages, new_tab, ready, transcript  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config", "switchboard")
STATE = os.path.join(HOME, ".agents", "state", "switchboard")
WINDOWS = os.name == "nt"  # the PC, which reaches the Mac's sessions over ssh; the Mac runs it on its own
HERE_IS = "PC" if WINDOWS else "Mac"
HOST = os.environ.get("SWITCHBOARD_HOST", "")  # this machine's Tailscale address: not on the LAN or the internet. Required to serve or tell, not for `remote`, `list` or `read`, which the PC runs on the Mac
PEER = os.environ.get("SWITCHBOARD_PEER", "workmac" if WINDOWS else "")  # ssh host whose sessions show as "mac:<pane>"
PEER_SCRIPT = "~/retinue/members/switchboard/switchboard.py"
PANE = re.compile(r"^[\w:.-]{1,40}$")  # what herdr pane ids look like; anything else never reaches a shell on the Mac
PORT = int(os.environ.get("SWITCHBOARD_PORT", 8791))
HA = os.environ.get("SWITCHBOARD_HA", "")  # Home Assistant, host:port; required to serve
NOTIFY = "mobile_app_pixel_10"
D1_URL = "http://localhost:11434/v1/systemone"
D1_MODEL = "d1:3b-q8_0" if WINDOWS else "d1:2b"  # d1:2b ships only for MLX
D1_SURE = 0.9  # 40 test sentences: 0 wrong direct routes at 0.9 on both models (2b sends 15 direct, 3b-q8_0 9), 2 at 0.7
PART = 480  # the watch shows 500-600 characters of a notification
NO_ANSWER_AFTER = 600  # seconds idle with no new text before saying so
TAG = os.environ.get("SWITCHBOARD_TAG", "sbp" if WINDOWS else "sb")  # each machine answers only replies to its own notifications
MAX_PER_MINUTE = 30  # messages and recordings; far more than one person talks, far less than an attacker wants
APP_WAIT_WINDOW = 12  # seconds; the app asks every 3. If it closes or stalls, notifications resume
OPERATOR_IDLE = 55 * 60  # seconds untouched before the Operator closes, so the next one starts on the current setup
LATEST = os.path.join(STATE, "latest.json")
LIVE = need("SWITCHBOARD_LIVE", "live.py's address") if WINDOWS else os.environ.get("SWITCHBOARD_LIVE", "")  # live.py, which asks questions of the Operator and shows its answers; none on the Mac
if WINDOWS:  # as steno runs it on the PC (its config for the PC): the system Python lacks Parakeet's packages
    TRANSCRIBE = [os.path.join(HOME, "parakeet-venv", "Scripts", "python.exe"), os.path.join(HOME, "transcribe-media", "transcribe.py")]
    TRANSCRIBE_ENV = {"WHISPER_CPP_BIN": r"F:\whisper.cpp\build-cublas-11.8\Release\whisper-cli.exe",
                      "WHISPER_CPP_MODEL": r"F:\whisper.cpp\models\ggml-large-v3-turbo.bin"}
    MEMO, MEMORY = f"python {HOME}\\.optmem\\memo", os.path.join(STATE, "assistant-memory")
    ME = f"uv run --quiet --script {HERE}\\switchboard.py".replace("\\", "/")
else:
    TRANSCRIBE, TRANSCRIBE_ENV = [os.path.join(HOME, ".agents/skills/transcribe-media/transcribe.sh")], {}
    MEMO, MEMORY, ME = "~/.optmem/memo", "~/.agents/state/switchboard/assistant-memory", os.path.join(HERE, "switchboard.py")
MAX_AUDIO = 20_000_000  # about 10 minutes
EAR_TIMEOUT = 30  # seconds Live's ear gets (it takes about 1 s, or says "busy" after 10) before this runs its own
# On J: the NAS copies them every day, and steno, which watches raw/, makes the videos searchable later.
MEDIA = need("SWITCHBOARD_MEDIA", "the folder uploads are kept in") if WINDOWS else os.environ.get("SWITCHBOARD_MEDIA", os.path.join(STATE, "media"))
PRIVATE = private_media.folder()  # where every upload waits, and private ones stay until they're deleted
PRIVATE_IDLE = 2 * 3600  # seconds after its session last did anything
PRIVATE_MAX = 24 * 3600  # seconds after it was sent, whatever happens
MAX_MEDIA = 1_000_000_000  # one message's files together
MAX_PIECE = 8_000_000
MAX_LABEL = 4_000_000  # one photo, shrunk by pantry's page to well under a megabyte
MIN_FREE = 100_000_000_000  # below this much room on the drive, uploads are refused
MAX_FILES = 50
FILE_ID = re.compile(r"^[0-9a-f]{32}$")  # an upload's name on disk: anything else never reaches a path
FILES = re.compile(r"(\s*\[(?:Private f|F)iles on the [^\]]*\])+$")  # what with_files adds to what you said
PRIVATE_FILES = re.compile(r"\[Private files on the \w+: ([^\]]*/([0-9a-f]{32})/[^\]]*)\]$")


def read(name):
    with open(os.path.join(CONFIG, name), encoding="utf-8") as f:
        return f.read().strip()


def log(**event):
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, "log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **event}) + "\n")


# --- herdr ---------------------------------------------------------------------------------------

class Asleep(Exception):
    """The Mac didn't answer ssh: asleep, or away."""


def remote(*args, text=""):
    """This script on the Mac (`remote ...` below), over ssh. Anything to say travels on stdin.
    paramiko, not ssh.exe: Windows' OpenSSH client hung most calls made from Python (2026-11-15), stalling after connecting."""
    assert all(PANE.match(a) for a in args), args
    import paramiko
    config = paramiko.SSHConfig.from_path(os.path.join(HOME, ".ssh", "config")).lookup(PEER)
    client = paramiko.SSHClient()
    client.load_system_host_keys(os.path.join(HOME, ".ssh", "known_hosts"))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        try:
            client.connect(config["hostname"], username=config.get("user"), key_filename=config.get("identityfile"), timeout=4, banner_timeout=4, auth_timeout=8)
        except (OSError, paramiko.SSHException) as e:
            raise Asleep() from e
        stdin, stdout, stderr = client.exec_command(" ".join([PEER_SCRIPT, "remote", *args]), timeout=30)
        stdin.write(text.encode())
        stdin.channel.shutdown_write()
        out, code = stdout.read().decode(), stdout.channel.recv_exit_status()
        if code:
            raise RuntimeError(f"Mac {args[0]}: {stderr.read().decode().strip()[-200:]}")
        return json.loads(out)
    finally:
        client.close()


mac_seen = {}  # the Mac's sessions as last seen, shown greyed while it sleeps
mac_awake = None


def mac_sessions(pane=None):
    global mac_awake
    if not PEER:
        return []
    try:
        found = [{**a, "pane_id": "mac:" + a["pane_id"], "machine": "Mac"} for a in remote("sessions", *([pane[4:]] if pane else []))]
    except Asleep:
        mac_awake = False
        return [{**a, "asleep": True, "agent_status": "asleep"} for a in mac_seen.values() if not pane or a["pane_id"] == pane]
    mac_awake = True
    if not pane:
        mac_seen.clear()
    mac_seen.update((a["pane_id"], a) for a in found)
    return found


def sessions(where=None):
    """Open sessions on this machine, then the Mac's when this is the PC. where: 'here', 'mac', or both."""
    return (local_sessions() if where != "mac" else []) + (mac_sessions() if where != "here" else [])


def local_sessions():
    """Open Claude sessions, each with the tab label and a name for the notification title."""
    labels = {t["tab_id"]: t.get("label") or "" for t in herdr("tab", "list").get("tabs", [])}
    found = []
    for a in herdr("agent", "list").get("agents", []):
        if a.get("agent") == "claude":
            title = a.get("terminal_title_stripped") or ""
            found.append({**a, "machine": HERE_IS, "label": labels.get(a.get("tab_id"), ""), "name": "Operator" if labels.get(a.get("tab_id")) == "operator" else title or labels.get(a.get("tab_id")) or a["pane_id"]})
    return found


def session(pane):
    found = mac_sessions(pane) if pane.startswith("mac:") else local_sessions()
    return next((s for s in found if s["pane_id"] == pane), None)


def asked(agent):
    """The first and latest things you said to it, or (None, None)."""
    if "first" in agent:  # a Mac session: read there
        return agent["first"], agent["latest"]
    path = transcript(agent)
    said = messages(path, "user") if path else []
    return (said[0][1], said[-1][1]) if said else (None, None)


def last_answer(agent):
    if "answer" in agent:
        return tuple(agent["answer"])
    path = transcript(agent)
    said = messages(path, "assistant") if path else []
    return said[-1] if said else (None, None)


def system_prompt(system):
    """memory-prompt.md, then the tab's own prompt, with this machine's paths filled in, as one file."""
    parts = []
    for name in ("memory-prompt.md", "media-prompt.md", system):
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            parts.append(f.read())
    text = "\n\n".join(parts).replace("{MEMO}", MEMO).replace("{MEMORY}", MEMORY).replace("{SWITCHBOARD}", ME)
    os.makedirs(os.path.join(STATE, "prompts"), exist_ok=True)
    path = os.path.join(STATE, "prompts", f"{uuid.uuid4().hex}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def open_tab(label, text, system, *flags):
    """A new tab in the voice workspace running Claude; text goes in as its first message once it's ready (None: nothing is sent)."""
    pane = new_tab("voice", label, HOME)
    quote = (lambda path: f"'{path}'") if WINDOWS else shlex.quote  # PowerShell drops double quotes on the way to a native exe: none here
    claude = " ".join(["claude", "--dangerously-skip-permissions", *flags, "--settings", quote(private_media.settings_file()), "--append-system-prompt-file", quote(system_prompt(system))])
    herdr("pane", "run", pane, f"$env:MEMORY_DIR='{MEMORY}'; {claude}" if WINDOWS else claude)
    if text is not None:
        threading.Thread(target=first_message, args=(pane, text), daemon=True).start()
    return pane


def first_message(pane, text):
    """Through herdr, not the command line, so nothing dictated is ever parsed by a shell."""
    if ready(pane):
        herdr("agent", "prompt", pane, text)
    else:
        log(error="new tab never became ready", pane=pane)


# --- deciding where it goes ----------------------------------------------------------------------

def rule(text, open_sessions):
    """A target you named: ('new', rest), ('pane', session), or None when you didn't."""
    m = re.match(r"\s*new (?:chat|session)\b[\s,.:;-]*(.*)", text, re.I | re.S)
    if m:
        return ("new", m.group(1).strip() or text)
    m = re.match(r"\s*(?:tell|ask)\s+(?:the\s+)?([\w-]+)", text, re.I)
    if m:
        word = re.compile(rf"\b{re.escape(m.group(1))}\b", re.I)
        hits = [s for s in open_sessions if word.search(" ".join([s["label"], s.get("terminal_title_stripped") or "", os.path.basename(s.get("cwd") or "")]))]
        if len(hits) == 1:
            return ("pane", hits[0])
    return None


def d1_options(open_sessions):
    options = {"new_chat": "Start a brand new chat. Use when the message is a new question or task unrelated to every session below."}
    for s in open_sessions:
        if s["label"] == "operator":
            continue
        first, latest = asked(s)
        first, latest = first or "?", latest or "?"
        options[s["pane_id"]] = f"Open session '{s['name']}' in {s.get('cwd')}. First message: {first[:220]} Latest message: {latest[:220]}"
    return options


def d1(text, open_sessions):
    """(pick, confidence); (None, 0) when the model can't answer, which sends it to the Operator."""
    body = {"model": D1_MODEL, "state": f"Dictated from a smartwatch: {text}", "questions": {"route": {
        "type": "choice", "criteria": d1_options(open_sessions),
        "instructions": "Where should this dictated message go? A session only if the message clearly continues that session's work; otherwise a new chat."}}}
    started = time.time()
    try:
        req = urllib.request.Request(D1_URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
        # Its fallback is the Operator anyway; when another session has Ollama busy with a big model, d1 queues for a minute.
        with urllib.request.urlopen(req, timeout=10) as r:
            a = json.load(r)["answers"]["route"]
        names = {x["pane_id"]: x["name"] for x in open_sessions}
        top = sorted(a.get("probabilities", {}).items(), key=lambda kv: -kv[1])[:3]
        log(event="d1", text=text, pick=names.get(a["choice"], a["choice"]), confidence=round(a["confidence"], 3), options=len(body["questions"]["route"]["criteria"]),
            seconds=round(time.time() - started, 1),
            top=[[names.get(k, k), round(v, 3)] for k, v in top])
        return a["choice"], a["confidence"]
    except Exception as e:
        log(error=f"d1: {e}", seconds=round(time.time() - started, 1))
        return None, 0


def decide(text, open_sessions, ask=d1):
    """(lane, target, text, confidence). target: 'new', a session, or 'operator'."""
    named = rule(text, open_sessions)
    if named and named[0] == "new":
        return "rule", "new", named[1], None
    if named:
        return "rule", named[1], text, None
    pick, confidence = ask(text, open_sessions)
    if confidence >= D1_SURE:
        if pick == "new_chat":
            return "d1", "new", text, confidence
        target = next((s for s in open_sessions if s["pane_id"] == pick), None)
        if target:
            return "d1", target, text, confidence
    return "operator", "operator", text, confidence


# --- answers back ----------------------------------------------------------------------------------

def split(text, size=PART):
    """Parts of at most size characters, broken after a sentence where there is one."""
    parts, rest = [], text.strip()
    while len(rest) > size:
        cut = max(rest.rfind(mark, 0, size) for mark in (". ", "! ", "? ", "\n"))
        cut = cut + 1 if cut > size // 2 else (rest.rfind(" ", 0, size) if rest.rfind(" ", 0, size) > 0 else size)
        parts.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return parts + [rest] if rest else parts


def remember(title, text, pane):
    """The newest thing we told you, for the watch app. A file, so it survives a restart."""
    os.makedirs(STATE, exist_ok=True)
    with open(LATEST, "w") as f:
        json.dump({"from": title, "text": text, "pane": pane, "seen": False}, f)


def take_latest():
    """What you haven't read yet, once: opening the app again goes straight to listening."""
    try:
        with open(LATEST) as f:
            latest = json.load(f)
    except (OSError, ValueError):
        return {}
    if latest.pop("seen", True):
        return {}
    with open(LATEST, "w") as f:
        json.dump({**latest, "seen": True}, f)
    return latest


app_waiting_at = 0  # when the watch app last asked for an answer it is sitting there waiting for


def notify(title, text, pane):
    remember(title, text, pane)
    if time.time() - app_waiting_at < APP_WAIT_WINDOW:  # it's about to show this, and a notification would cover it
        return
    parts = split(text) or ["(no text)"]
    for i, part in enumerate(parts, 1):
        data = {"title": f"{title} ({i}/{len(parts)})" if len(parts) > 1 else title, "message": part,
                "data": {"tag": f"{TAG}|{pane}|{uuid.uuid4().hex[:8]}", "actions": [{"action": "REPLY", "title": "Reply"}]}}
        req = urllib.request.Request(f"http://{HA}/api/services/notify/{NOTIFY}", json.dumps(data).encode(),
                                     {"Authorization": f"Bearer {read('ha-token')}", "Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=20).close()
        except Exception as e:
            log(error=f"notify: {e}", pane=pane)


live_asks = {}  # Operator pane -> (Live card ids, when sent) for each message sent to it from Live, oldest first, until the Operator answers
last_reply = {}  # Operator pane -> (when its latest reply was seen, its words, its name), for cards that turn out to have been answered by it
TURN_MARGIN = 3  # a message sent less than this before a reply was seen may have missed that turn (polls are 2 s apart), so it waits for the next


def live_tell(ids, text, failed=False):
    """Live shows and speaks the answer when a phone is there. True when it did: then there is nothing to notify."""
    if not LIVE:
        return False
    req = urllib.request.Request(LIVE + "/live/answer", json.dumps({"ids": ids, "text": text, "failed": failed}).encode(),
                                 {"Authorization": "Bearer " + read("secret"), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return bool(json.load(r).get("shown"))
    except Exception as e:
        log(error=f"live: {e}")  # live.py is down: the notification is the way it reaches you
        return False


def take_asks(pane, before=None):
    """The card ids waiting on this pane's answer that were sent at or before `before` (None: all of them), in the order sent."""
    with lock:
        groups = live_asks.get(pane, [])
        taken = [g for g in groups if before is None or g[1] <= before]
        groups[:] = [g for g in groups if g not in taken]
        if not groups:
            live_asks.pop(pane, None)
    return [i for g in taken for i in g[0]]


def answer_out(title, text, pane, before=None):
    """An answer. If it answers questions from Live, Live gets it first, and a notification goes only when no phone was there to see it.
    A reply answers every Live message sent to the Operator before its turn ended (`before`; None: all): messages sent to a busy Operator are folded into the turn it is running or joined into the next, and either way one reply answers several (2026-11-26: five messages, one reply).
    shortcut: a message dictated on the watch to the same Operator in between has no card, and its reply is the Live cards' too; match replies to messages if that is ever wrong."""
    ids = take_asks(pane, before)
    shown = bool(ids) and live_tell(ids, text)
    if ids:
        log(event="live answer", pane=pane, cards=ids, to="live" if shown else "notification")
    if not shown:
        notify(title, text, pane)


def fail_asks(pane, why):
    """The watcher gave up. A message sent before the Operator's last reply was answered by it (it just wasn't seen to be), so it gets that reply; only what was sent after, and never answered, is told it wasn't."""
    reply = last_reply.pop(pane, None)
    late = take_asks(pane, reply[0]) if reply else []
    if late:
        log(event="live answer", pane=pane, cards=late, to="live: late" if live_tell(late, reply[1]) else "live: late, not shown")
    ids = take_asks(pane)
    if ids:
        log(event="live answer", pane=pane, cards=ids, to="live: gave up")
        live_tell(ids, why, failed=True)


# shortcut: watchers live in memory, so a restart loses answers still in flight; persist them if restarts become routine.
watching, again, lock = set(), set(), threading.Lock()


def watch(pane, seen):
    """Send the session's next answer. Only one watcher per pane: a second message extends it."""
    started = waited_from = time.time()
    patience, told_blocked = NO_ANSWER_AFTER, False
    while True:
        time.sleep(2)
        agent = session(pane)
        if not agent:
            if time.time() - started < 60:  # a brand-new tab takes a while to show up as a claude agent in herdr
                continue
            log(event="pane gone", pane=pane)
            break
        status = agent.get("agent_status")
        if status == "asleep" and time.time() - waited_from > NO_ANSWER_AFTER:
            break
        if status == "blocked" and not told_blocked:
            notify(agent["name"], f"{agent['name']} is waiting on you.", pane)
            told_blocked = True
        if status == "working":
            waited_from, told_blocked = time.time(), False
        if status not in ("idle", "done"):
            continue
        said, text = last_answer(agent)
        if said and said != seen:
            last_reply[pane] = (time.time(), text, agent["name"])
            answer_out(agent["name"], text, pane, time.time() - TURN_MARGIN)
            log(event="answered", pane=pane, chars=len(text))
            seen, waited_from = said, time.time()
            with lock:
                if pane not in again and pane not in live_asks:  # nothing queued behind this one, nor sent too late for it
                    watching.discard(pane)
                    return
                again.discard(pane)
            patience = 20  # the queued message was usually answered in that same reply
            continue
        if time.time() - waited_from > patience:
            if patience == NO_ANSWER_AFTER:
                notify(agent["name"], f"No answer from {agent['name']}. It may not have received your message.", pane)
                log(event="no answer", pane=pane)
            break
    fail_asks(pane, "The Operator didn't answer.")  # reached only when the loop gave up
    with lock:
        watching.discard(pane)
        again.discard(pane)


def start_watching(pane, seen, live=None):
    """live: ids of the Live cards this message came from, noted in the same breath as the watch, so an answer never finds one without the other."""
    with lock:
        if live:
            live_asks.setdefault(pane, []).append((live, time.time()))
        if pane in watching:
            again.add(pane)
            return
        watching.add(pane)
    threading.Thread(target=watch, args=(pane, seen), daemon=True).start()


def operator_stale(agent, touched, now):
    """True when the Operator is resting, nothing waits on its answer, and its transcript hasn't changed in OPERATOR_IDLE."""
    return agent.get("agent_status") in ("idle", "done") and agent["pane_id"] not in watching and now - touched > OPERATOR_IDLE


def operator_touched(agent, now):
    """When the Operator last did anything: its transcript's change time. A tab with no transcript yet (woken, never used) counts from when it was opened, or first seen if switchboard restarted since."""
    path = transcript(agent)
    return os.path.getmtime(path) if path else opening.setdefault(agent["pane_id"], now)


def close_idle_operators(now=None):
    now = now or time.time()
    for s in local_sessions():
        if s["label"] != "operator":
            continue
        touched = operator_touched(s, now)  # read before closing, which writes the transcript
        if operator_stale(s, touched, now):
            herdr("tab", "close", s["tab_id"])
            log(event="operator closed", pane=s["pane_id"], idle_minutes=round((now - touched) / 60))


def close_idle_operator():
    """Its memory is in OptMem, so closing it loses nothing; the next message opens a fresh one. Unsent uploads and finished private files go too."""
    while True:
        time.sleep(60)
        try:
            drop_unsent()
            sweep_private()
        except Exception as e:
            log(error=f"uploads: {e}")
        try:
            close_idle_operators()
        except Exception as e:
            log(error=f"idle close: {e}")


def send_to(agent, text, live=None):
    """Returns the pane it went to, as do the others below."""
    if agent.get("asleep"):
        raise Asleep()
    seen, _ = last_answer(agent)
    if agent.get("machine") == "Mac" and PEER:
        remote("prompt", agent["pane_id"][4:], text=text)
    else:
        herdr("agent", "prompt", agent["pane_id"], text)  # joins any unsent text in the box, then submits
    start_watching(agent["pane_id"], seen, live)
    return agent["pane_id"]


def new_chat(text):
    label = "-".join(re.findall(r"[a-z0-9]+", text.lower())[:4]) or "voice"
    pane = open_tab(label, text, "voice-prompt.md")
    start_watching(pane, None)
    return pane


operator_lock = threading.Lock()  # finding or opening the Operator is one message at a time: two at once each found none, and each opened one
opening = {}  # pane -> when it was opened, for a tab herdr doesn't list as a Claude agent yet (it takes seconds)
OPENING_S = 120


def to_operator(text, open_sessions=None, live=None):
    """live: ids of the Live cards this is the question for. open_sessions is only for callers that have one: it is looked at again here, since it may be seconds old and the Operator may have opened since."""
    with operator_lock:
        found = next((s for s in local_sessions() if s["label"] == "operator"), None)
        if found:
            return send_to(found, text, live)
        pane = next((p for p, at in opening.items() if time.time() - at < OPENING_S), None)
        if pane:  # an earlier message is opening it: this one goes in behind
            threading.Thread(target=first_message, args=(pane, text), daemon=True).start()
        else:
            pane = open_operator(text)
        start_watching(pane, None, live)
        return pane


def open_operator(text=None):
    """A new Operator tab, noted as opening. Needs operator_lock."""
    pane = open_tab("operator", text, "operator-prompt.md", "--model", "opus", "--effort", "medium")
    opening[pane] = time.time()
    return pane


def wake_operator():
    """Makes sure an Operator tab is open or opening, and sends it nothing, so a phone opening Live doesn't make the first request wait for the tab to start (about 100 s). True when it opened one.
    A tab nobody uses is closed by the idle close after OPERATOR_IDLE like any other (counted from when it opened)."""
    with operator_lock:
        if any(s["label"] == "operator" for s in local_sessions()) or any(time.time() - at < OPENING_S for at in opening.values()):
            return False
        pane = open_operator()
    log(event="operator woken", pane=pane)
    return True


def handle(text):
    """Route one dictated message. Returns the confirmation shown on the watch."""
    open_sessions = sessions()
    lane, target, body, confidence = decide(text, open_sessions)
    log(event="route", lane=lane, target=target if isinstance(target, str) else target["pane_id"], confidence=confidence, text=text)
    if target == "new":
        new_chat(body)
        return "New chat, working..."
    if target == "operator":
        to_operator(body, open_sessions)
        return "Sent to Operator"
    send_to(target, body)
    return f"Sent to {target['name']}"[:100]


def row_info(x):
    """The same glance herdr's sidebar gives: status, context size, and how long the prompt cache has left."""
    tokens = x.get("tokens") or {}
    context = next((v for k, v in tokens.items() if k.startswith("ctx_")), None)
    cache = "cold" if "cache_exp" in tokens else tokens.get("cache_warn") or tokens.get("cache_ok")
    status = "on screen" if x.get("focused") else x.get("agent_status") or "?"
    return " · ".join(p for p in (status, context, cache) if p)


def chat(pane):
    """The session's recent conversation, newest first, so the top of the screen is what's happening now."""
    if pane.startswith("mac:") and PEER:
        try:
            return {**remote("chat", pane[4:]), "pane": pane}
        except Asleep:
            return {"from": mac_seen.get(pane, {}).get("name", "Mac"), "text": "The Mac is asleep.", "pane": pane}
    agent = session(pane)
    if not agent:
        return {"from": "Closed", "text": "That session is gone.", "pane": pane}
    path = transcript(agent)
    lines = conversation(path) if path else []
    text, used = [], 0
    for who, words in reversed(lines):
        entry = f"{who}: {words}"
        if used + len(entry) > 5500:
            text.append(entry[: max(0, 5500 - used)] + "...")
            break
        text.append(entry)
        used += len(entry)
    return {"from": agent["name"], "text": "\n\n".join(text) or "Nothing said yet.", "pane": pane}


def voice_id():
    return next((w["workspace_id"] for w in herdr("workspace", "list").get("workspaces", []) if w.get("label") == "voice"), None)


def name(x):
    if x["name"] not in ("Claude Code", x["pane_id"]):
        return x["name"]
    first = asked(x)[0]  # the generic title tells you nothing, so show what it was asked
    return first[:38] if first else x["name"]


def session_list():
    """For the watch app's list: voice tabs first, then the rest, busiest first within each; a sleeping Mac's last."""
    voice = voice_id()
    rows = []
    for x in sessions():
        if x["label"] == "operator":
            continue
        info = "Mac asleep" if x.get("asleep") else row_info(x)
        rows.append({"pane": x["pane_id"], "name": name(x), "status": "on screen" if x.get("focused") else x.get("agent_status"),
                     "where": os.path.basename(x.get("cwd") or "") or "~", "voice": x.get("voice", x.get("workspace_id") == voice),
                     "machine": x.get("machine", HERE_IS), "asleep": bool(x.get("asleep")),
                     "info": f"Mac · {info}" if x.get("machine") == "Mac" and PEER and not x.get("asleep") else info})
    order = {"blocked": 0, "working": 1, "done": 2, "idle": 3}
    return sorted(rows, key=lambda r: (r["asleep"], not r["voice"], order.get(r["status"], 4)))[:24]


def history(limit=50):
    """Everything said or typed, newest first, marked sent when the same text then went somewhere. From log.jsonl alone."""
    heard, deleted = [], {}
    try:
        with open(os.path.join(STATE, "log.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("event") in ("audio", "typed") and e.get("text"):
                    heard.append({"at": e["at"], "text": e["text"], "sent": False})
                elif e.get("event") in ("route", "reply") and e.get("text"):
                    for h in reversed(heard[-5:]):  # a transcript is sent within moments, if at all
                        if h["text"] == words(e["text"]) and not h["sent"]:
                            h["sent"], h["to"] = True, e.get("target") or e.get("pane") or ""
                            hidden = PRIVATE_FILES.search(e["text"])
                            if hidden:
                                h["private"], h["id"] = len(hidden[1].split(", ")), hidden[2]
                            break
                elif e.get("event") == "private deleted":
                    deleted[e["id"]] = e["at"]
    except OSError:
        pass
    for h in heard:
        when = deleted.get(h.pop("id", None))
        if when:
            h["deleted"] = when
    return heard[::-1][:limit]


def remote_cli(args):
    """What the PC asks of this Mac over ssh. Prints JSON."""
    if args[0] == "sessions":
        voice = voice_id()
        found = [s for s in local_sessions() if s["label"] != "operator" and (len(args) == 1 or s["pane_id"] == args[1])]
        print(json.dumps([{**s, "name": name(s), "voice": s.get("workspace_id") == voice,
                           **dict(zip(("first", "latest"), asked(s))), "answer": list(last_answer(s))} for s in found]))
    elif args[0] == "chat":
        print(json.dumps(chat(args[1])))
    elif args[0] == "prompt":
        herdr("agent", "prompt", args[1], sys.stdin.read())
        print("null")


def picked(text, target):
    """You chose by hand: log what d1 would have done, which is what tuning it needs. Not for the Operator, which d1 never picks: three Live questions at once made three calls that all timed out against a busy Ollama."""
    log(event="route", lane="picked", target=target, text=text)
    if target != "operator":
        threading.Thread(target=lambda: d1(text, sessions()), daemon=True).start()


def reply_to(pane, text, said=""):
    """Send to the session that told you something. Returns the confirmation."""
    open_sessions = sessions()
    agent = next((s for s in open_sessions if s["pane_id"] == pane), None)
    log(event="reply", pane=pane, found=bool(agent), text=text)
    if agent:
        send_to(agent, text)
        return f"Sent to {agent['name']}"[:100]
    # you closed that tab
    to_operator(f'(Replying to an earlier message, whose tab is closed. It said: "{said[:300]}") {text}', open_sessions)
    return "Tab closed: sent to Operator"


def on_reply(event):
    """A voice reply to one of our notifications goes to the session that sent it."""
    parts = (event.get("tag") or "").split("|")
    text = (event.get("reply_text") or "").strip()
    if len(parts) != 3 or parts[0] != TAG or not text:
        return
    try:
        reply_to(parts[1], text, event.get("message", ""))
    except Asleep:
        notify("Not sent", "The Mac is asleep, so that reply wasn't sent.", parts[1])


async def listen():
    import websockets
    while True:
        try:
            async with websockets.connect(f"ws://{HA}/api/websocket") as ws:
                await ws.recv()
                await ws.send(json.dumps({"type": "auth", "access_token": read("ha-token")}))
                if json.loads(await ws.recv()).get("type") != "auth_ok":
                    raise RuntimeError("Home Assistant refused the token")
                await ws.send(json.dumps({"id": 1, "type": "subscribe_events", "event_type": "mobile_app_notification_action"}))
                async for raw in ws:
                    m = json.loads(raw)
                    if m.get("type") == "event":
                        await asyncio.to_thread(on_reply, m["event"]["data"])
        except Exception as e:
            log(error=f"listener: {e}")
            await asyncio.sleep(10)


def levels(pcm):
    """Loudness of each 100 ms, summarised, to tune fast mode's "done talking" rule (watch-app/src/pkjs/endpoint.js).
    Mirrors its rule: speech is a slice louder than SPEECH_RATIO x max(quietest slice, FLOOR_MIN); keep the numbers in step."""
    import array, math
    samples = array.array("h", pcm[: len(pcm) // 2 * 2])
    rms = sorted(math.sqrt(sum(x * x for x in samples[i:i + 1600]) / 1600) for i in range(0, len(samples) - 1599, 1600))
    if not rms:
        return {}
    floor = next((r for r in rms if r > 0), 0)
    pick = lambda q: round(rms[min(len(rms) - 1, int(q * len(rms)))])
    return {"floor": round(floor), "p25": pick(.25), "p50": pick(.5), "p75": pick(.75), "p90": pick(.9),
            "speech_share": round(sum(r > max(floor, 35) * 3 for r in rms) / len(rms), 2)}  # FLOOR_MIN 35, SPEECH_RATIO 3


def transcribe_live(pcm):
    """Text of the same audio from the ear Live keeps loaded (a start per recording costs 6 to 9 s; this costs well under one). Raises when it is down, busy, or couldn't hear it."""
    req = urllib.request.Request(LIVE + "/live/transcribe", pcm, {"Authorization": "Bearer " + read("secret"), "Content-Type": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=EAR_TIMEOUT) as r:
        return json.load(r)["text"]


def transcribe(pcm):
    """Text of 16 kHz, 16-bit mono PCM: from Live's ear when it answers, else through the same transcriber as everything else on this Mac."""
    if LIVE:
        try:
            return transcribe_live(pcm)
        except Exception as e:
            log(error=f"live ear: {e}; transcribing here")  # dictation never waits on Live being up
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "voice.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(pcm)
        out = subprocess.run([*TRANSCRIBE, path], capture_output=True, text=True, encoding="utf-8", timeout=120, env={**os.environ, **TRANSCRIBE_ENV})
        if out.returncode:
            raise RuntimeError(f"transcribe: {out.stderr.strip()[-200:]}")
        with open(out.stdout.strip().splitlines()[-1], encoding="utf-8") as f:
            return " ".join(f.read().split())


# --- photos and videos -------------------------------------------------------------------------------
# A file comes up in pieces to PRIVATE/incoming/<id>.part, where nothing copies it. When its message is sent it moves to
# MEDIA/<day>/<id>-<name>, or, when private, to PRIVATE/<its message>/<id>-<name>, which is deleted whole.

media_lock = threading.Lock()


def part(fid):
    return os.path.join(PRIVATE, "incoming", fid + ".part")


def add_piece(fid, offset, size, body):
    """(status, bytes it now has, or why not). A piece that came before, or leaves a gap, changes nothing: the sender carries on from what we have."""
    if not FILE_ID.match(fid) or offset < 0 or size < 1 or offset + len(body) > size:
        return 400, "Bad request"
    if size > MAX_MEDIA:
        return 413, "Over 1 GB, not sent"
    with media_lock:  # a retry can overlap the piece it repeats
        os.makedirs(os.path.join(PRIVATE, "incoming"), exist_ok=True)
        if shutil.disk_usage(PRIVATE).free - size < MIN_FREE:
            return 507, "The PC's drive is nearly full, not sent"
        with open(part(fid), "ab") as f:
            if f.tell() == offset:
                f.write(body)
            return 200, f.tell()


def remove_unsent(fid):
    with media_lock:
        if os.path.exists(part(fid)):
            os.remove(part(fid))


def drop_unsent(now=None):
    """Uploads whose message never went. Sent files are kept forever."""
    for path in glob.glob(os.path.join(PRIVATE, "incoming", "*.part")):
        if (now or time.time()) - os.path.getmtime(path) > 86400:
            remove_unsent(os.path.basename(path)[:-5])


def safe_name(name):
    """Letters, digits, dots and dashes only, so a name can't leave its folder or break the message it's put in."""
    base = re.sub(r"[^A-Za-z0-9.]+", "-", re.split(r"[/\\]", name)[-1])
    stem, ext = os.path.splitext(base.strip(".-"))
    return ((stem.strip(".-")[:50] or "file") + ext.lower()[:10]).strip(".-") or "file"


def take_files(media):
    """Move each uploaded file to where it belongs; returns (paths kept, private paths). None when one isn't all here.
    Again after a failed send finds the same ones, wherever the lock put them then."""
    with media_lock:
        at = {}
        for m in media:
            moved = glob.glob(os.path.join(MEDIA, "*", m["id"] + "-*")) + glob.glob(os.path.join(PRIVATE, "*", m["id"] + "-*"))
            at[m["id"]] = moved[0] if moved else part(m["id"])
            if not os.path.exists(at[m["id"]]) or os.path.getsize(at[m["id"]]) != m["size"]:
                return None
        message = next((m["id"] for m in media if m.get("private")), "")
        kept, hidden = [], []
        for m in media:
            private = m.get("private", False)
            here = at[m["id"]]
            root = PRIVATE if private else MEDIA
            if not os.path.abspath(here).startswith(os.path.join(os.path.abspath(root), "")) or here == part(m["id"]):
                folder = os.path.join(root, message if private else time.strftime("%Y-%m-%d"))
                os.makedirs(folder, exist_ok=True)
                here = shutil.move(here, os.path.join(folder, f"{m['id']}-{safe_name(m['name'])}"))
            (hidden if private else kept).append(here.replace("\\", "/"))
        return kept, hidden


def with_files(text, kept, hidden):
    for what, paths in (("Files", kept), ("Private files", hidden)):
        if paths:
            text += f" [{what} on the {HERE_IS}: {', '.join(paths)}]"
    return text.strip()


def may_see_private(pane):
    """A tab switchboard opened, which can't open what's in PRIVATE. A closed one's messages go to the Operator."""
    if pane.startswith("mac:"):
        return False
    s = session(pane)
    return not s or s.get("workspace_id") == voice_id()


def sent_private(hidden, pane):
    """Start the clock on a sent message's private files."""
    for folder in {os.path.dirname(p) for p in hidden}:
        with open(os.path.join(folder, ".sent.json"), "w") as f:
            json.dump({"pane": pane, "sent": time.time()}, f)


def forget(folder, why):
    shutil.rmtree(folder)
    log(event="private deleted", id=os.path.basename(folder), why=why)


def sweep_private(now=None):
    """Delete private files that are done with: the sessions aren't trusted to remember. Only folders named like ours."""
    now = now or time.time()
    for folder in glob.glob(os.path.join(PRIVATE, "*")):
        if not FILE_ID.match(os.path.basename(folder)):
            continue
        try:
            marker = os.path.join(folder, ".sent.json")
            if not os.path.exists(marker):  # moved here, but its message never went
                if now - os.path.getmtime(folder) > PRIVATE_MAX:
                    forget(folder, "never sent")
                continue
            with open(marker) as f:
                sent = json.load(f)
            agent = session(sent["pane"])
            path = agent and transcript(agent)
            last = max(os.path.getmtime(marker), os.path.getmtime(path) if path else 0)
            os.utime(marker, (last, last))  # outlives the session's tab
            if now - sent["sent"] > PRIVATE_MAX:
                forget(folder, "a day old")
            elif now - last > PRIVATE_IDLE:
                forget(folder, "idle")
        except Exception as e:  # open in something, say: the next minute tries again
            log(error=f"private: {e}", id=os.path.basename(folder))


def done(path):
    """`switchboard.py done <path>`: delete that message's private files now. False when it isn't one of ours."""
    inside = os.path.relpath(os.path.realpath(path), os.path.realpath(PRIVATE)).replace("\\", "/").split("/")[0]
    folder = os.path.join(PRIVATE, inside)
    if not FILE_ID.match(inside) or not os.path.isdir(folder):
        return False
    forget(folder, "done")
    return True


def words(text):
    """What you said or typed, without what with_files added."""
    return FILES.sub("", text).strip() or "(files only)"


# --- the door ----------------------------------------------------------------------------------------

recent = collections.deque()


def within_limit(now=None):
    now = now or time.time()
    while recent and now - recent[0] > 60:
        recent.popleft()
    recent.append(now)
    return len(recent) <= MAX_PER_MINUTE


class Door(BaseHTTPRequestHandler):
    def reply(self, status, text, limit=100):
        body = text[:limit].encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/label":  # pantry, with a secret of its own: it can read labels and nothing else here
            return self.label(int(self.headers.get("Content-Length") or 0))
        if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + read("secret")):
            log(error="refused: bad secret", client=self.client_address[0])
            return self.reply(401, "Refused")
        size = int(self.headers.get("Content-Length") or 0)
        if self.path in ("/voice", "/audio") and not within_limit():
            log(error="rate limit", path=self.path)
            return self.reply(429, "Too many messages, not sent")
        if self.path == "/operator/wake":  # Live: a phone opened it. Returns at once; opening the tab takes a while
            threading.Thread(target=wake_operator, daemon=True).start()
            return self.reply(200, "Waking")
        if self.path == "/history":
            return self.reply(200, json.dumps(history()), limit=200_000)
        if self.path == "/status":
            if PEER:
                mac_sessions()  # refreshes mac_awake
            return self.reply(200, json.dumps({"here": HERE_IS, "mac": "awake" if not PEER or mac_awake else "asleep"}))
        if self.path == "/sessions":
            return self.reply(200, json.dumps(session_list()), limit=20_000)
        if self.path == "/chat":
            return self.reply(200, json.dumps(chat(self.rfile.read(min(size, 200)).decode(errors="ignore"))), limit=20_000)
        if self.path == "/latest":
            if self.rfile.read(size) == b"waiting":
                global app_waiting_at
                app_waiting_at = time.time()
            else:
                log(event="app opened")  # the phone asks once at launch; times a slow "Starting" screen
            return self.reply(200, json.dumps(take_latest()), limit=20_000)
        if self.path == "/audio" and 0 < size <= MAX_AUDIO:
            try:  # only transcribes: nothing runs until the app sends the text you approved to /voice
                started = time.time()
                pcm = self.rfile.read(size)
                received = time.time()
                text = transcribe(pcm)
                log(event="audio", text=text, bytes=size, chars=len(text), seconds=round(time.time() - started, 1),
                    upload_seconds=round(received - started, 1), transcribe_seconds=round(time.time() - received, 1), levels=levels(pcm))
                return self.reply(200, text, limit=2000)
            except Exception as e:
                log(error=f"audio: {e}")
                return self.reply(500, "Couldn't transcribe")
        if self.path in ("/media", "/media/remove"):
            return self.media(size)
        if self.path != "/voice" or size > 64_000:
            return self.reply(400, "Bad request")
        try:
            data = json.loads(self.rfile.read(size))
            text = data.get("text", "").strip()
            if data.get("typed"):  # shortcut: one line, as a line break might submit half a message in a session's box; keep them if herdr proves safe
                text = " ".join(text.split())
            media = [{"id": m["id"], "size": m["size"], "name": m["name"], "private": m.get("private", False)} for m in data.get("media") or []]
            if not (text or media) or len(media) > MAX_FILES or not all(FILE_ID.match(m["id"]) and type(m["size"]) is int and type(m["name"]) is str and type(m["private"]) is bool for m in media):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, "Bad request")
        try:
            if sum(m["size"] for m in media) > MAX_MEDIA:
                return self.reply(200, "Over 1 GB, not sent")
            hidden = []
            if media:
                target = data.get("reply_to") or data.get("to") or "operator"
                if any(m["private"] for m in media) and target not in ("new", "operator") and not may_see_private(target):
                    return self.reply(200, "Private: Operator or New chat only, not sent")
                taken = take_files(media)
                if taken is None:
                    return self.reply(200, "Files not all here, not sent")
                kept, hidden = taken
                text = with_files(text, kept, hidden)
            if data.get("typed"):
                log(event="typed", text=words(text))
            if media and not data.get("reply_to") and not data.get("to"):  # the rules and d1 read only words
                log(event="route", lane="files", target="operator", text=text)
                sent_private(hidden, to_operator(text, sessions()))
                return self.reply(200, "Sent to Operator")
            if data.get("reply_to"):  # the watch app: a reply, or a session picked from its list
                picked(text, data["reply_to"])
                confirm = reply_to(data["reply_to"], text, data.get("said", ""))
                sent_private(hidden, data["reply_to"])
                return self.reply(200, confirm)
            to = data.get("to")  # the app's list, or the Operator's `tell` command
            if to:
                picked(text, to)
                agent = None if to in ("new", "operator") else session(to)
                if to == "operator":
                    live = data.get("live")  # a question from Live: its answer goes back to these cards
                    ids = [str(i)[:64] for i in live] if isinstance(live, list) else [str(live)[:64]] if live else None
                    pane = to_operator(text, None, ids)
                    sent_private(hidden, pane)
                    if ids:
                        log(event="live ask", pane=pane, cards=ids)
                    return self.reply(200, "Sent to Operator")
                if to == "new":
                    sent_private(hidden, new_chat(text))
                elif not agent:
                    return self.reply(404, "No such session")
                else:
                    send_to(agent, text)
                return self.reply(200, "Sent")
            self.reply(200, handle(text))
        except Asleep:
            log(error="Mac asleep", text=text)
            self.reply(200, "Mac asleep, not sent")
        except Exception as e:
            log(error=f"handle: {e}", text=text)
            self.reply(500, f"{HERE_IS} error, not sent")

    def label(self, size):
        try:
            secret = read("label-secret")
        except OSError:
            secret = ""  # no file: pantry isn't set up, so nobody gets in
        if not secret or not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + secret):
            log(error="refused: bad label secret", client=self.client_address[0])
            return self.reply(401, "Refused")
        if not within_limit():
            return self.reply(429, "Too many, try again in a minute")
        code = self.headers.get("X-Barcode", "")
        if not 0 < size <= MAX_LABEL or not label.BARCODE.match(code):
            self.rfile.read(min(size, MAX_LABEL))
            return self.reply(400, "Bad request")
        started = time.time()
        try:
            fields = label.read_label(self.rfile.read(size), code)
        except OSError as e:
            log(error=f"label: {e}", code=code)
            return self.reply(502, "Couldn't read the label")
        log(event="label", code=code, seconds=round(time.time() - started, 1), name=fields["name"])
        self.reply(200, json.dumps(fields), limit=2000)

    def media(self, size):
        if size > MAX_PIECE:
            self.rfile.read(min(size, MAX_AUDIO))  # or the sender sees a broken connection instead of the answer
            return self.reply(400, "Bad request")
        body = self.rfile.read(size)
        fid = self.headers.get("X-Media-Id", "")
        try:
            if self.path == "/media/remove":
                if not FILE_ID.match(fid):
                    return self.reply(400, "Bad request")
                remove_unsent(fid)
                return self.reply(200, "Removed")
            status, has = add_piece(fid, int(self.headers.get("X-Media-Offset", "")), int(self.headers.get("X-Media-Size", "")), body)
        except ValueError:
            return self.reply(400, "Bad request")
        except OSError as e:
            log(error=f"media: {e}")
            return self.reply(500, "The PC couldn't save it")
        self.reply(status, json.dumps({"have": has}) if status == 200 else has)

    def log_message(self, *a):
        pass


def tell(to, text):
    req = urllib.request.Request(f"http://{need('SWITCHBOARD_HOST', 'the Tailscale address of this machine')}:{PORT}/voice", json.dumps({"text": text, "to": to}).encode(),
                                 {"Authorization": "Bearer " + read("secret"), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(r.read().decode())
    except urllib.error.HTTPError as e:
        sys.exit(e.read().decode())


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "tell":
        tell(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 2 and sys.argv[1] == "list":  # for the Operator: every session, both machines
        print(json.dumps(session_list(), indent=1))
    elif len(sys.argv) == 3 and sys.argv[1] == "read":
        print(chat(sys.argv[2])["text"])
    elif len(sys.argv) == 3 and sys.argv[1] == "done":
        print("Deleted" if done(sys.argv[2]) else sys.exit("Not a private file"))
    elif len(sys.argv) > 2 and sys.argv[1] == "remote":
        remote_cli(sys.argv[2:])
    else:
        HOST, HA = need("SWITCHBOARD_HOST", "the Tailscale address of this machine"), need("SWITCHBOARD_HA", "Home Assistant, host:port")
        private_media.keep_ignored()  # the picture-copying hook's ignore file follows the private-folder setting
        threading.Thread(target=lambda: asyncio.run(listen()), daemon=True).start()
        threading.Thread(target=close_idle_operator, daemon=True).start()
        ThreadingHTTPServer((HOST, PORT), Door).serve_forever()
