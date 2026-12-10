"""A fake `ssh` to a fake Windows PC, installed first on PATH by tests/test_clips.py.

It does what ssh + cmd.exe + a Windows program do to a command string, then runs it
here: %VAR% expands, `^` escapes outside quotes, quotes group and vanish (MSVCRT
splitting), and a drive-letter path X:\\a\\b reads $FAKE_PC_ROOT/X/a/b. So the real quoting code is
exercised end to end, with real ffmpeg producing the audio.

    FAKE_PC_PATH   the PC's PATH (default: this machine's); no ffmpeg on it and the
                   fake answers the way cmd.exe does
    FAKE_PC_DOWN   set: the PC is unreachable, and the fake fails the way ssh does
                   (exit 255, a resolver error on stderr)
"""

import os
import re
import shutil
import subprocess
import sys


def cmd_carets(line):
    """cmd.exe's second pass: `^` escapes the next character outside quotes. cmd's
    quote state flips on EVERY `"`: it knows nothing of MSVCRT's backslash escapes."""
    out, quoted, i = [], False, 0
    while i < len(line):
        c = line[i]
        if c == '"':
            quoted = not quoted
        elif c == "^" and not quoted and i + 1 < len(line):
            i += 1
            c = line[i]
        out.append(c)
        i += 1
    return "".join(out)


def msvcrt_split(line):
    """The program's own split of its command line: 2n backslashes + `"` are n
    backslashes and a quote toggle, 2n+1 are n and a literal quote; `""` inside quotes
    is a literal quote; other backslashes are literal."""
    args, cur, quoted, have, i = [], [], False, False, 0
    while i < len(line):
        c = line[i]
        if c == "\\":
            n = len(line[i:]) - len(line[i:].lstrip("\\"))
            if i + n < len(line) and line[i + n] == '"':
                cur.append("\\" * (n // 2))
                if n % 2:
                    cur.append('"')
                    i += n + 1
                    continue
                i += n
                continue
            cur.append("\\" * n)
            i += n
            continue
        if c == '"':
            if quoted and line[i + 1:i + 2] == '"':
                cur.append('"')
                i += 2
                continue
            quoted, have = not quoted, True
        elif c.isspace() and not quoted:
            if cur or have:
                args.append("".join(cur))
            cur, have = [], False
        else:
            cur.append(c)
        i += 1
    if cur or have:
        args.append("".join(cur))
    return args


def cmd_split(line):
    """What a Windows program's argv is, given the line cmd.exe was handed (after
    %VAR% expansion): cmd's caret/quote pass, then MSVCRT's split."""
    return msvcrt_split(cmd_carets(line))


def main(argv):
    if os.environ.get("FAKE_PC_DOWN"):
        sys.stderr.write("ssh: Could not resolve hostname fakepc: "
                         "nodename nor servname provided, or not known\r\n")
        return 255
    rest = argv[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] == "-o" else rest[1:]
    command = " ".join(rest[1:])
    # cmd.exe's first pass: %NAME% expands wherever it is, inside quotes or not.
    command = re.sub(r"%([^%]+)%", lambda m: os.environ.get(m.group(1), m.group(0)), command)
    args = cmd_split(command)
    root = os.environ["FAKE_PC_ROOT"]
    args = [os.path.join(root, a[0], *re.split(r"[\\/]", a[3:]))
            if re.match(r"^[A-Za-z]:[\\/]", a) else a for a in args]
    exe = shutil.which(args[0], path=os.environ.get("FAKE_PC_PATH", os.environ["PATH"]))
    if exe is None:
        sys.stderr.write(f"'{args[0]}' is not recognized as an internal or external "
                         "command,\r\noperable program or batch file.\r\n")
        return 1
    return subprocess.run([exe, *args[1:]]).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv))
