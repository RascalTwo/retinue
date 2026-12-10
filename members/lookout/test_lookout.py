"""python3 test_lookout.py: the watcher's logic, with Slack and herdr faked. Prints ok."""
import json, os, tempfile
import lookout as lk

lk.CFG.update(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.example.json"))))

tmp = tempfile.mkdtemp()
lk.STATE_DIR, lk.STATE, lk.INBOX = tmp, os.path.join(tmp, "state.json"), os.path.join(tmp, "inbox")
calls, said = [], []


def msg(c, ts, text="", thread_ts=None, **kw):
    return {"channel": c, "ts": ts, "thread_ts": thread_ts, "subtype": None, "user": None, "from": "Azure",
            "text": text, "attachments": [], "files": [], **kw}


replies = {}
history = {}


def fake_browse(args):
    calls.append(args)
    out = {"history": {c: history.get(c, []) for c in args["history"]}, "replies": {}, "names": {"U1": "Ana"}}
    for t in args["threads"]:
        out["replies"][t["c"] + "|" + t["ts"]] = replies.get(t["c"] + "|" + t["ts"], [])
    if args["discover"]:
        out["channels"] = {"C1": "alerts-api-prod"}
    return out


lk.browse, lk.say = fake_browse, said.append

# The role file carries the config's context and the addendum, and nothing is left to fill in.
lk.CONFIG_DIR = tmp
open(os.path.join(tmp, "role-addendum.md"), "w").write("Use the read-only profile.")
role = open(lk.role_file()).read()
assert "my-api, my-web, my-infra" in role and "the platform team" in role
assert "{{" not in role and role.endswith("Use the read-only profile.")

# A config missing its workspace stops the start with a message naming the file.
open(os.path.join(tmp, "config.json"), "w").write("{}")
try:
    lk.load_config()
except SystemExit as e:
    assert "slack_team" in str(e) and tmp in str(e)
else:
    raise AssertionError("no exit")

# First run: discovers channels and starts from now, so nothing old is sent.
s = lk.load()
lk.tick(s, 1000.0)
assert s["seen"] == {"C1": "1000.000000"} and not said and calls[0]["discover"] and calls[0]["history"] == {}

# A new alert is sent, its thread watched; a broadcast reply in the channel is not a second alert.
history["C1"] = [msg("C1", "1010.000001", "Sev3 ProbeFailed"), msg("C1", "1011.000001", "bc", thread_ts="1010.000001")]
lk.tick(s, 1030.0)
assert len(said) == 1 and said[0].startswith(lk.MARK) and "1 new alert from Slack" in said[0] and "Sev3 ProbeFailed" in said[0]
assert "https://my-workspace.slack.com/archives/C1/p1010000001" in said[0] and s["seen"]["C1"] == "1011.000001"
assert list(s["threads"]) == ["C1|1010.000001"] and not s["pending"]
inbox = os.listdir(lk.INBOX)
assert len(inbox) == 1 and json.load(open(os.path.join(lk.INBOX, inbox[0])))[0]["ts"] == "1010.000001"

# A later reply in its thread is forwarded, named, and marks the thread active.
history["C1"] = []
replies["C1|1010.000001"] = [msg("C1", "1100.000001", "I restarted it", thread_ts="1010.000001", user="U1", **{"from": None})]
lk.tick(s, 1200.0)
assert "1 thread reply" in said[-1] and "From: Ana" in said[-1] and "?thread_ts=1010.000001" in said[-1]
assert s["threads"]["C1|1010.000001"] == {"seen": "1100.000001", "active": 1200.0}

# A thread quiet for 24 hours stops being watched.
replies.clear()
lk.tick(s, 1200.0 + lk.QUIET + 1)
assert s["threads"] == {}

# Slack failing: nothing for 10 minutes, then one message, then one on recovery.
n = len(said)
lk.browse = lambda a: (_ for _ in ()).throw(RuntimeError("signed out"))
lk.tick(s, 100000.0)
lk.tick(s, 100000.0 + lk.FAIL_AFTER - 1)
assert len(said) == n
lk.tick(s, 100000.0 + lk.FAIL_AFTER)
lk.tick(s, 100000.0 + lk.FAIL_AFTER + 30)
assert len(said) == n + 1 and "can't read Slack" in said[-1] and "signed out" in said[-1]
lk.browse = fake_browse
lk.tick(s, 100700.0)
assert len(said) == n + 2 and "Reading Slack again" in said[-1] and s["failing_since"] is None

# When the tab won't take the message, the batch waits for the next tick.
history["C1"] = [msg("C1", "100800.000001", "Sev1 down")]
lk.say = lambda t: (_ for _ in ()).throw(RuntimeError("agent_blocked"))
lk.tick(s, 100800.0)
assert len(s["pending"]) == 1 and json.load(open(lk.STATE))["pending"][0]["text"] == "Sev1 down"
lk.say, history["C1"] = said.append, []
lk.tick(s, 100830.0)
assert not s["pending"] and "Sev1 down" in said[-1]

# A long batch is cut, and points at the file.
big = [{**msg("C1", f"{i}.0", "x" * 3000), "kind": "alert", "channel_name": "a", "link": "l"} for i in range(10)]
text = lk.batch_message(big, "/p.json")
assert len(text) < lk.MAX_MESSAGE + 200 and text.endswith("read the rest in /p.json")

# The tab closes when idle only if you spoke after its latest alert.
closed = []
lk.find = lambda label: {"agent_status": "idle", "tab_id": "t", "pane_id": "p"}
lk.transcript = lambda a: lk.STATE  # any file: its mtime is "now", so the test sets idle through `now`
lk.herdr = lambda *a: closed.append(a)
lk.messages = lambda p, role: [("1", lk.MARK + " 1 new alert"), ("2", "thanks, looks right")]
lk.close_if_idle(os.path.getmtime(lk.STATE) + lk.stale.__defaults__[0] + 1)
assert closed == [("tab", "close", "t")]
lk.messages = lambda p, role: [("1", "hi"), ("2", lk.MARK + " 1 new alert")]
lk.close_if_idle(os.path.getmtime(lk.STATE) + 10**6)
assert closed == [("tab", "close", "t")]
print("ok")
