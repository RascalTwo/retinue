#!/usr/bin/env python3
"""caretaker: the home lab assistant's herdr tab on this PC: open it, message it, read it, close it when idle.

  python caretaker.py send < message.txt   open it if needed, submit the message (stdin), print its pane
  python caretaker.py wait                 block until it finishes, then print its last answer
  python caretaker.py read                 print its last answer now
  python caretaker.py close-idle           close it once untouched for 55 minutes (run by a scheduled task)

The message travels on stdin and reaches herdr as an argument list, so no shell ever parses it."""
import json, os, subprocess, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "shared"))
import private_media  # noqa: E402
from herdr_session import find as find_label, herdr, new_tab, ready, stale, transcript  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, ".agents", "state", "caretaker")
MEMORY = os.path.join(STATE, "memory")
LABEL = "caretaker"
CLAUDE = "claude --dangerously-skip-permissions --model opus --effort medium"


def log(**event):
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, "log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **event}) + "\n")


def server_up():
    """herdr's server runs from the herdr-server scheduled task; start it if it isn't running."""
    try:
        herdr("workspace", "list")
        return
    except RuntimeError as e:
        if "server_not_running" not in str(e):
            raise
    subprocess.run(["schtasks", "/run", "/tn", "herdr-server"], capture_output=True, timeout=30)
    for _ in range(30):
        time.sleep(1)
        try:
            herdr("workspace", "list")
            return
        except RuntimeError:
            pass
    raise RuntimeError("herdr's server didn't start (scheduled task herdr-server)")


def find():
    """The caretaker's agent (its tab is labelled caretaker), or None."""
    return find_label(LABEL)


def role_file():
    """role.md with this machine's paths filled in, then the machine facts from STATE/role.local.md
    (host names, the homelab repo's path: private, so they live outside the repo)."""
    local = os.path.join(STATE, "role.local.md")
    if not os.path.exists(local):
        raise RuntimeError(f"set the machine facts (NAS and PC names, homelab repo path) in {local}; see role.local.example.md")
    with open(os.path.join(HERE, "role.md"), encoding="utf-8") as f:
        role = f.read().replace("{DIR}", HERE).replace("{HOME}", HOME).replace("{MEMORY}", MEMORY)
    with open(local, encoding="utf-8") as f:
        role += "\n## Local facts\n\n" + f.read()
    out = os.path.join(STATE, "role.generated.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(role)
    return out


def open_tab():
    """A new tab in the caretaker workspace, running Claude with the role (role_file), waited for until it's ready."""
    pane = new_tab(LABEL, LABEL, HOME)
    # PowerShell runs this line. No double quotes anywhere: Windows PowerShell 5.1 drops them on the way to native exes.
    herdr("pane", "run", pane, f"$env:MEMORY_DIR='{MEMORY}'; {CLAUDE} --settings '{private_media.settings_file()}' --append-system-prompt-file '{role_file()}'")
    agent = ready(pane)
    if not agent:
        raise RuntimeError(f"the caretaker in pane {pane} didn't become ready in 90 s")
    log(event="opened", pane=pane)
    return agent


def last_answer(path):
    """The text of the assistant's messages since the last real user message."""
    said = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            content = (m.get("message") or {}).get("content")
            if m.get("type") == "user" and (isinstance(content, str) or any(c.get("type") == "text" for c in content or [])):
                said = []  # a tool result is also type user, but carries no text block
            elif m.get("type") == "assistant":
                said += [c["text"] for c in content or [] if c.get("type") == "text"]
    return "\n\n".join(said).strip()


def send(text):
    server_up()
    agent = find() or open_tab()
    herdr("agent", "prompt", agent["pane_id"], text)
    log(event="sent", pane=agent["pane_id"], chars=len(text))
    print(agent["pane_id"])


def wait():
    time.sleep(3)  # let a just-sent message start the turn
    while True:
        agent = find()
        if not agent:
            sys.exit("no caretaker is open")
        if agent.get("agent_status") == "blocked":
            sys.exit(f"the caretaker is waiting on a prompt in its terminal (pane {agent['pane_id']})")
        if agent.get("agent_status") in ("idle", "done"):
            return read(agent)
        time.sleep(3)


def read(agent=None):
    agent = agent or find()
    path = agent and transcript(agent)
    if not path:
        sys.exit("no caretaker is open")
    print(last_answer(path))


def close_idle():
    try:
        agent = find()
    except RuntimeError as e:
        if "server_not_running" in str(e):
            return  # nothing is open, and starting a server just to check would be silly
        raise
    path = agent and transcript(agent)
    if path:
        touched, now = os.path.getmtime(path), time.time()  # read before closing, which writes the transcript
        if stale(agent, touched, now):
            herdr("tab", "close", agent["tab_id"])
            log(event="closed", pane=agent["pane_id"], idle_minutes=round((now - touched) / 60))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if cmd == "send":
            text = sys.stdin.buffer.read().decode("utf-8").strip()
            if not text:
                sys.exit("nothing to send: pipe the message in on stdin")
            send(text)
        elif cmd == "wait":
            wait()
        elif cmd == "read":
            read()
        elif cmd == "close-idle":
            close_idle()
        else:
            sys.exit(__doc__)
    except RuntimeError as e:
        log(error=str(e), cmd=cmd)
        sys.exit(str(e))
