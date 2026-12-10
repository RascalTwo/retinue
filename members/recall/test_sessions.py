"""uv run --with numpy --with pytest pytest -q"""

import json

import recall
import sessions
from test_recall import fake_embed


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))


def claude(kind, content, **kw):
    return {"type": kind, "sessionId": "s1", "cwd": "/w", "timestamp": "2026-10-01T10:00:00Z",
            "message": {"content": content}, **kw}


def codex(role, kind, text):
    return {"type": "response_item", "payload": {"type": "message", "role": role,
                                                 "content": [{"type": kind, "text": text}]}}


def test_only_prompts_and_prose_are_kept(tmp_path):
    """GIVEN a Claude Code session and a Codex session with harness text, tool I/O and thinking
    THEN turns() keeps what the person typed and what the assistant said, nothing else"""
    write(tmp_path / "c.jsonl", [
        claude("user", "fix the flaky date test<system-reminder>be nice</system-reminder>"),
        claude("user", "Base directory for this skill: /x"),
        claude("user", "use short commit messages", isMeta=True),
        claude("user", "<command-name>/clear</command-name>"),
        claude("assistant", [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "It fails at midnight."},
                             {"type": "tool_use", "input": {"command": "pytest"}}]),
        claude("user", [{"type": "tool_result", "content": "3 passed"}]),
        '{"type": "assistant", "message": {"content": [{"type": "te',  # live, half-written
    ])
    ts, meta = sessions.turns(tmp_path / "c.jsonl")
    assert [(t["role"], t["text"]) for t in ts] == [("user", "fix the flaky date test"),
                                                    ("assistant", "It fails at midnight.")]
    assert meta == {"tool": "claude", "session": "s1", "cwd": "/w", "started": "2026-10-01T10:00:00Z"}

    write(tmp_path / "x.jsonl", [
        {"type": "session_meta", "payload": {"id": "x1", "cwd": "/w"}},
        codex("developer", "input_text", "You are Codex"),
        codex("user", "input_text", "# AGENTS.md instructions\n..."),
        codex("user", "input_text", "<environment_context>...</environment_context>"),
        codex("user", "input_text", "rename the flag"),
        codex("assistant", "output_text", "Renamed it."),
    ])
    ts, meta = sessions.turns(tmp_path / "x.jsonl")
    assert [t["text"] for t in ts] == ["rename the flag", "Renamed it."] and meta["tool"] == "codex"


def test_sync_puts_changes_drops_deleted_and_marks_subagents(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "HOME", tmp_path)
    monkeypatch.setattr(sessions, "ROOTS", [tmp_path / ".claude/projects"])
    monkeypatch.setenv("RECALL_DIR", str(tmp_path / "db"))
    monkeypatch.setattr(recall, "embed", fake_embed)
    main = tmp_path / ".claude/projects/p/s1.jsonl"
    write(main, [claude("user", "deploy the grafana dashboard")])
    write(tmp_path / ".claude/projects/p/s1/subagents/agent-a.jsonl",
          [claude("user", "find the dashboard json", isSidechain=True)])

    assert sessions.sync() == {"put": 2, "dropped": 0, "held": 0}
    assert sessions.sync() == {"put": 0, "dropped": 0, "held": 2}
    docs = json.loads(json.dumps({d: json.loads(m) for d, m in recall.connect().execute(
        "SELECT doc, meta FROM docs")}))
    assert docs[".claude/projects/p/s1/subagents/agent-a.jsonl"]["parent"] == "s1"
    assert recall.search(recall.connect(), "grafana", mode="keyword")[0]["doc"] == ".claude/projects/p/s1.jsonl"

    main.unlink()
    assert sessions.sync() == {"put": 0, "dropped": 1, "held": 2}


def test_only_this_machines_chats_are_indexed(tmp_path, monkeypatch):
    """GIVEN a chat of this machine and one mirrored from the peer
    THEN only this machine's goes into its part, marked with its machine; the peer's stays a file"""
    monkeypatch.setattr(sessions, "HOME", tmp_path)
    monkeypatch.setattr(sessions, "MIRROR", tmp_path / ".cache/recall/peers")
    monkeypatch.setattr(sessions, "ROOTS", [tmp_path / ".claude/projects"])
    monkeypatch.setenv("RECALL_DIR", str(tmp_path / "db"))
    monkeypatch.setattr(recall, "embed", fake_embed)
    write(tmp_path / ".claude/projects/p/m.jsonl", [claude("user", "on the mac")])
    write(tmp_path / ".cache/recall/peers/pc/.claude/projects/p/w.jsonl", [claude("user", "on the pc")])

    sessions.sync()
    machines = {d: json.loads(m).get("machine") for d, m in recall.connect().execute("SELECT doc, meta FROM docs")}
    assert machines == {".claude/projects/p/m.jsonl": recall.MACHINE}


def test_turns_around_a_hit_returns_the_window_with_each_turns_index(tmp_path, capsys):
    """GIVEN a session of ten turns
    WHEN `sessions turns FILE --around 5 --window 2`, near the start, and with no --around
    THEN the window is turns 3-7 each carrying its index (the one chunk.turn counts in), clipped at the
    start, and the whole session when asked for plainly"""
    write(tmp_path / "c.jsonl", [claude("user" if i % 2 == 0 else "assistant",
                                        f"turn {i}" if i % 2 == 0 else [{"type": "text", "text": f"turn {i}"}])
                                 for i in range(10)])
    def run(*a):
        sessions.main(["turns", str(tmp_path / "c.jsonl"), *a])
        return json.loads(capsys.readouterr().out)
    window, meta = run("--around", "5", "--window", "2")
    assert [(t["i"], t["text"]) for t in window] == [(i, f"turn {i}") for i in range(3, 8)]
    assert meta["session"] == "s1"
    assert [t["i"] for t in run("--around", "0", "--window", "2")[0]] == [0, 1, 2]
    assert [t["i"] for t in run("--around", "5")[0]] == list(range(2, 9))
    whole = run()[0]
    assert len(whole) == 10 and "i" not in whole[0]
