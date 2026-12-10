#!/usr/bin/env python3
"""The parts that don't need herdr. Run: python test_caretaker.py"""
import json, os, tempfile
import caretaker as ct

hour = 3600
assert ct.stale({"agent_status": "idle"}, 0, hour)  # 60 minutes untouched
assert not ct.stale({"agent_status": "idle"}, 0, 50 * 60)  # 50: still in use
assert not ct.stale({"agent_status": "working"}, 0, hour)  # mid-job

lines = [
    {"type": "user", "message": {"content": "first question"}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "old answer"}]}},
    {"type": "user", "message": {"content": [{"type": "text", "text": "is the NAS healthy?"}]}},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
    {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},  # a tool result, not a new question
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Checking the pool."}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Yes, all disks are healthy."}]}},
]
with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
    f.write("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
assert ct.last_answer(f.name) == "Checking the pool.\n\nYes, all disks are healthy.", ct.last_answer(f.name)
os.unlink(f.name)

role = open(os.path.join(ct.HERE, "role.md"), encoding="utf-8").read()
assert "memo wake" in role and "caretaker" in role and "--private" in role
assert '"' not in ct.CLAUDE and '"' not in ct.MEMORY  # the launch line must stay free of double quotes (see open_tab)
# It's started unable to open private photos and videos, which the Operator may hand it.
ran = []
ct.new_tab, ct.ready, ct.log = lambda *a: "c:1", lambda p: {"pane_id": p}, lambda **k: None
ct.herdr = lambda *a: ran.append(a)
ct.private_media.STATE = tempfile.mkdtemp()
ct.STATE = tempfile.mkdtemp()
try:
    ct.open_tab()
    raise AssertionError("opened without role.local.md")
except RuntimeError as e:
    assert "role.local.md" in str(e)
open(os.path.join(ct.STATE, "role.local.md"), "w", encoding="utf-8").write("- NAS: my-nas\n")
ct.open_tab()
generated = open(os.path.join(ct.STATE, "role.generated.md"), encoding="utf-8").read()
assert "NAS: my-nas" in generated and ct.HERE in generated and "{DIR}" not in generated and "{HOME}" not in generated
assert f"--settings '{ct.private_media.settings_file()}'" in ran[0][3] and '"' not in ran[0][3]
print("ok")
