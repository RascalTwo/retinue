"""Reads a product's label from a photo, for pantry's Photo fallback: one stripped `claude -p` on Haiku, about 4.5k tokens and 5 to 10 s,
because a session without the user's CLAUDE.md, skills, MCP servers and settings starts at about 2k tokens instead of about 63k (measured 2026-11-27).
The photo is written to a folder of its own for the run and deleted after it. A Hy-Vee or Aldi barcode also gets web search, on that store's site only."""

import json
import os
import re
import shutil
import subprocess
import tempfile

BARCODE = re.compile(r"^\d{6,14}$")  # as pantry's own check
STORES = {"0075450": ("Hy-Vee", "hy-vee.com"), "406146": ("Aldi", "aldi.us")}  # own-brand prefixes as 13 digits (research/widest-net-for-lookups.md); neither site looks up a barcode
SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "brand": {"type": "string"},
        "size": {"type": "string"},
        "piecesPerPack": {"type": "integer", "minimum": 1},
        "kind": {"type": "string", "enum": ["fridge", "freezer", "cupboard"]},
    },
    "required": ["name", "brand", "size", "piecesPerPack", "kind"],
}
SYSTEM = "You read grocery product labels from photos and answer only with the requested fields."
TIMEOUT = 120


def store(code):
    return next((s for p, s in STORES.items() if code.zfill(13).startswith(p)), None)  # shortcut: a UPC-E (8-digit) own-brand code gets no search; expand it if one turns up


def prompt(path, code):
    ask = (f"Read the product photo at {path} (barcode {code}) and fill in what its label says: name (the product's name, without the brand), "
           "brand, size (the package's net size, like 12 oz; empty if the label doesn't show it), piecesPerPack (how many separately packed pieces are inside, "
           "like 6 cups; 1 if it is one thing), kind (where it is kept at home: fridge, freezer or cupboard).")
    s = store(code)
    return ask + (f" It is {s[0]}'s own brand: if the label leaves the name, size or pieces unclear, search {s[1]} for it, and only that site." if s else "")


def command(path, code, claude="claude"):
    tools = "Read,WebSearch" if store(code) else "Read"
    return [claude, "-p", prompt(path, code), "--model", "haiku", "--tools", tools, "--allowedTools", tools, "--json-schema", json.dumps(SCHEMA),
            "--output-format", "json", "--system-prompt", SYSTEM, "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence"]


def claude_path():
    return shutil.which("claude") or os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe" if os.name == "nt" else "claude")


def read_label(jpg, code, run=subprocess.run):
    """The label's fields, or OSError saying why not."""
    if not BARCODE.match(code):
        raise ValueError("not a barcode")
    with tempfile.TemporaryDirectory(prefix="label-") as folder:
        path = os.path.join(folder, "label.jpg")
        with open(path, "wb") as f:
            f.write(jpg)
        try:
            done = run(command(path, code, claude_path()), cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise OSError("claude took too long") from None
    try:
        out = json.loads(done.stdout)
        fields = out["structured_output"]
        if out.get("is_error") or set(fields) < set(SCHEMA["required"]):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise OSError(f"claude said {done.returncode}: {(done.stdout or done.stderr)[:120]}") from None
    return {k: fields[k] for k in SCHEMA["required"]}
