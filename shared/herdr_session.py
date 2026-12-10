"""The herdr side of a retinue member that keeps a Claude Code tab: run herdr, find or open the tab, read its transcript.

Members import it by path: sys.path.insert(0, os.path.join(HERE, "..", "..", "shared"))."""
import glob, json, os, subprocess, time

IDLE = 55 * 60  # seconds untouched before a long-lived tab closes: the prompt cache lasts an hour, so a fresh start then costs little more


def herdr(*args, timeout=60):
    out = subprocess.run(["herdr", *args], capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    text = out.stdout.strip()
    if out.returncode:
        raise RuntimeError(f"herdr {' '.join(args[:2])}: {(out.stderr or text).strip()[:300]}")
    return json.loads(text).get("result", {}) if text.startswith("{") else {}


def workspace(label, cwd):
    """The workspace's id, plus the tab a brand new workspace comes with, for the caller to close once it has its own."""
    for w in herdr("workspace", "list").get("workspaces", []):
        if w.get("label") == label:
            return w["workspace_id"], None
    made = herdr("workspace", "create", "--label", label, "--cwd", cwd, "--no-focus")
    return made["workspace"]["workspace_id"], made["tab"]["tab_id"]


def new_tab(workspace_label, label, cwd):
    """A new tab in that workspace; returns its pane id."""
    ws, spare = workspace(workspace_label, cwd)
    pane = herdr("tab", "create", "--workspace", ws, "--label", label, "--cwd", cwd, "--no-focus")["root_pane"]["pane_id"]
    if spare:
        herdr("tab", "close", spare)
    return pane


def find(label):
    """The Claude agent whose tab has this label, or None."""
    labels = {t["tab_id"]: t.get("label") for t in herdr("tab", "list").get("tabs", [])}
    return next((a for a in herdr("agent", "list").get("agents", [])
                 if a.get("agent") == "claude" and labels.get(a.get("tab_id")) == label), None)


def ready(pane, seconds=90):
    """Wait for the agent in this pane to be idle; returns it, or None after `seconds`."""
    for _ in range(seconds):
        time.sleep(1)
        agent = next((a for a in herdr("agent", "list").get("agents", []) if a.get("pane_id") == pane), None)
        if agent and agent.get("agent_status") in ("idle", "done"):
            return agent
    return None


def stale(agent, touched, now, idle=IDLE):
    return agent.get("agent_status") in ("idle", "done") and now - touched > idle


def transcript(agent):
    sid = (agent.get("agent_session") or {}).get("value", "")
    found = glob.glob(os.path.join(os.path.expanduser("~"), ".claude", "projects", "*", f"{sid}.jsonl")) if sid else []
    return found[0] if found else None


def _said(path):
    """(role, uuid, text) for each main-chain message with text, oldest first."""
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            role = r.get("type")
            if role not in ("user", "assistant") or r.get("isSidechain") or r.get("isMeta"):
                continue
            c = r.get("message", {}).get("content")
            if isinstance(c, list):
                c = "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
            if isinstance(c, str) and c.strip() and not c.lstrip().startswith("<"):
                yield role, r.get("uuid"), c


def messages(path, role):
    """(uuid, text) of each main-chain message of one role, oldest first."""
    return [(u, " ".join(c.split()) if role == "user" else c.strip()) for r, u, c in _said(path) if r == role]


def conversation(path):
    """(who, text) for both sides, in order."""
    return [("You" if r == "user" else "Claude", " ".join(c.split())) for r, _, c in _said(path)]
