"""Private settings (addresses, folders) are environment variables; the ones not already set are read from ~/.config/switchboard/env, KEY=value per line. Shared by switchboard.py and live/."""
import os

FILE = os.path.join(os.path.expanduser("~"), ".config", "switchboard", "env")

try:
    with open(FILE, encoding="utf-8") as f:
        for line in f:
            key, eq, value = line.strip().partition("=")
            if eq and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
except OSError:
    pass


def need(name, what):
    """The setting, or a stop at start that says where to put it."""
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"set {name} ({what}) in {FILE}")
    return value
