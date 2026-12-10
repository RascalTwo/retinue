"""Where private photos and videos wait until they're deleted, and the setting that keeps a Claude session from opening them.

Opening a picture writes it whole into the session's transcript, which is kept and backed up. The sessions they go to are started
with this setting and look through the read-image-locally and read-video-locally skills, which hand back only text."""
import json, os

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config", "switchboard")
STATE = os.path.join(HOME, ".agents", "state", "switchboard")
# Not under the data drive the NAS copies and steno watches, nor the user folder, which is backed up.
# Name your own in ~/.config/switchboard/private-folder; this default only keeps a bare install working.
DEFAULT = "C:/private-media" if os.name == "nt" else "/private/tmp/private-media"


def folder():
    """The folder named in ~/.config/switchboard/private-folder, or the default. Read when switchboard starts."""
    try:
        with open(os.path.join(CONFIG, "private-folder"), encoding="utf-8") as f:
            named = f.read().strip()
    except OSError:
        named = ""
    return named.replace("\\", "/").rstrip("/") or DEFAULT


def deny(path):
    """The rule against opening anything in it. //c/x is the spelling Claude Code obeys on Windows; //C:/x does nothing."""
    path = path.replace("\\", "/").strip("/")
    if path[1:2] == ":":
        path = path[0].lower() + path[2:]
    return f"Read(//{path}/**)"


def settings_file():
    """For claude --settings: a file, as PowerShell mangles JSON on a command line."""
    os.makedirs(STATE, exist_ok=True)
    path = os.path.join(STATE, "private-settings.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"permissions": {"deny": [deny(folder())]}}, f)
    return path


IGNORE = os.environ.get("TTYIMGSPOOL_IGNORE") or os.path.join(HOME, ".config", "ttyimgspool", "ignore")


def keep_ignored():
    """The folder's line in ttyimgspool's ignore file, so that hook (which copies pictures a tool call names) never copies a private one. True when it added the line.
    Only where the hook is installed (its config folder exists), and it never removes a line: a folder you moved away from stays ignored, which is harmless."""
    if not os.path.isdir(os.path.dirname(IGNORE)):
        return False
    here = folder()
    try:
        with open(IGNORE, encoding="utf-8") as f:
            have = f.read()
    except FileNotFoundError:
        have = ""
    if here in [x.strip() for x in have.splitlines()]:
        return False
    with open(IGNORE, "a", encoding="utf-8") as f:
        f.write(("" if not have or have.endswith("\n") else "\n") + "# Concierge's private photos and videos (retinue, shared/private_media.py)\n" + here + "\n")
    return True
