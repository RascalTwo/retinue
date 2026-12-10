"""Audio clips of a recording, cut by ffmpeg wherever the media lives.

Media never enters git, so a clip is cut on the machine that holds the file: here with
a local ffmpeg, or on the peer over `ssh <host> ffmpeg ... -` with the audio streamed
back on stdout. Nothing is ever written on the peer. Clips are cached on this machine
in a size-capped directory, oldest-accessed evicted first.

Format: 16 kHz mono 16-bit WAV. Every browser plays it (Ogg Opus only reached Safari
recently), it needs no encoder on either machine, and ffmpeg emits bare PCM that the
stdlib `wave` module wraps with a correct header — a WAV written to a pipe cannot seek
back to fill in its own lengths. 5 s is 160 KB: nothing, over the tailnet or the cache.
16 kHz is also exactly what the transcriber and the voiceprints hear.
"""

import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from .gitops import UNREACHABLE
from .paths import media_for_record, records_dir, relpath_of
from .report import locate
from .state import load_config, machine_id

RATE = 16000
MAX_SECONDS = 120          # a clip is a line of transcript, not the recording
DEFAULT_CAP = 500 * 1024 * 1024

# OBS writes track 1 = the mix, 2 = screen capture (the far end only), 3 = the mic
# (this room). docs/SPEAKERS.md. Counted among AUDIO streams, so the video stream's
# index never matters. Older recordings have one track: anything but the mix falls
# back to it, and the clip says which track it actually is.
TRACKS = {"mix": 0, "remote": 1, "mic": 2}


class ClipError(Exception):
    """A clip could not be made. `reason` is a stable token the UI can branch on."""
    reason = "clip-failed"
    http_status = 500
    exit_code = 1


class PeerUnreachable(ClipError):
    reason, http_status, exit_code = "peer-unreachable", 503, 6


class NoPeerHost(ClipError):
    reason, http_status, exit_code = "no-peer-host", 503, 6


class NoSuchRecord(ClipError):
    reason, http_status, exit_code = "no-such-record", 404, 4


class MediaAbsent(ClipError):
    reason, http_status, exit_code = "media-absent", 404, 7


class FfmpegMissing(ClipError):
    reason, http_status, exit_code = "ffmpeg-missing", 503, 8


class PastEnd(ClipError):
    reason, http_status, exit_code = "past-end", 422, 9


# --- where the media is --------------------------------------------------------


def source(repo, record):
    """A record -> (machine, media path as that machine spells it, cache identity).

    The machine is the record's first directory under records/, exactly as the sweep
    wrote it. Identity is the content hash when the record has one, so a moved or
    re-recorded file never serves a stale clip. A record whose media the sweep marked
    absent raises MediaAbsent here, before anything is run or ssh'd.
    """
    record = Path(record)
    relative = relpath_of(repo, record)
    machine = relative.split("/")[0]
    media = str(media_for_record(repo, record, machine))
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if data.get("media") == "absent":
        raise MediaAbsent(f"no media at {media}: the catalog marks it absent")
    return machine, media, data.get("sha256") or relative


SHELLS = ("cmd", "posix")


def peer_host(repo, machine):
    """(ssh host, its shell) serving `machine`'s media, from this machine's config.

    `media_hosts` maps a machine id (its records/ directory) to
    {"host": <ssh destination>, "shell": "cmd" | "posix"}: the shell the peer's sshd
    hands the command to, which decides how it is quoted. The old bare-string form
    means a Windows (cmd) peer. Never guessed: the peer's hostname alone would log in
    as the wrong user, and a path's shape says nothing about the peer's shell.
    """
    entry = load_config(repo).get("media_hosts", {}).get(machine)
    if isinstance(entry, str):
        entry = {"host": entry, "shell": "cmd"}
    if not entry or not entry.get("host"):
        raise NoPeerHost(f"no ssh host for {machine}'s media: add "
                         f'"media_hosts": {{"{machine}": {{"host": "<ssh host>", '
                         '"shell": "cmd"|"posix"}}}} to this machine\'s config')
    if entry.get("shell", "cmd") not in SHELLS:
        raise NoPeerHost(f"media_hosts.{machine}.shell must be one of {', '.join(SHELLS)}")
    return entry["host"], entry.get("shell", "cmd")


# --- cutting --------------------------------------------------------------------


def ffmpeg_argv(media, start, end, track):
    """ffmpeg reading one audio stream of `media` and writing bare PCM to stdout.

    `track` is a -map spec: "a:1" (the second audio stream) or "3" (absolute stream
    index), or None for ffmpeg's default.
    """
    argv = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", str(media)]
    if track is not None:
        argv += ["-map", f"0:{track}"]
    return argv + ["-t", f"{end - start:.3f}", "-ac", "1", "-ar", str(RATE),
                   "-f", "s16le", "-"]


_BARE = re.compile(r"[A-Za-z0-9_.:/\\=+-]+")


def cmd_quote(arg):
    r"""One argument for a cmd.exe command line that ffmpeg.exe re-splits.

    Windows OpenSSH hands the command to `cmd.exe /c`, and the program then splits its
    own command line (MSVCRT rules). Double quotes cover spaces and & | < > ^. The one
    thing quotes do not stop is %VAR% expansion, so each % is lifted out of the quotes
    and caret-escaped: "a"^%"b" reaches ffmpeg as a%b. MSVCRT reads backslashes right
    before a quote as escapes (2n+1 of them make a literal quote), so the run that ends
    each quoted piece is doubled: "D:\rec\\"^%"x" reaches ffmpeg as D:\rec\%x rather
    than breaking out of the quotes. Windows filenames cannot contain ".
    """
    if _BARE.fullmatch(arg):
        return arg
    if '"' in arg or any(c < " " for c in arg):
        # CR/LF end a cmd.exe line, and no other control character belongs in a path
        raise ValueError(f"cannot pass a double quote or control character to cmd.exe: "
                         f"{arg!r}")
    pieces = (piece + "\\" * (len(piece) - len(piece.rstrip("\\"))) for piece in arg.split("%"))
    return "^%".join(f'"{piece}"' for piece in pieces)


def _is_drive_path(media):
    return len(media) > 2 and media[1] == ":" and media[0].isalpha() and media[2] in "\\/"


def remote_command(argv, media, shell):
    """The command string for the peer's shell (config, never the path), quoted for it."""
    if shell == "posix":
        return shlex.join(argv)
    if not _is_drive_path(media):
        raise NoPeerHost(f"{media} is not a drive-letter path, so not a Windows (cmd) "
                         "peer's: set this machine's media_hosts shell to posix")
    return " ".join(cmd_quote(a.replace("/", "\\") if a == media else a) for a in argv)


# Evening out a clip's loudness for a listener: dynamic, so a room recording that swings
# from a near voice to a far one within one line comes out level, not just the clip as a
# whole raised or lowered. Measured on a voice that drops 33x mid-clip: these settings
# (100 ms frames, a 5-frame window, gain up to 40x) leave under 6x; the defaults-ish
# 150 ms / 15 / 15x left 27x, and speechnorm 30x.
EVEN = "dynaudnorm=f=100:g=5:p=0.9:m=40"


def video_argv(media, start, end, even=False):
    """ffmpeg writing [start, end) as a small streamable MP4 to stdout: the first video
    stream at 540 lines, with the first audio track (OBS's all-track mix) beside it,
    evened out (EVEN) when asked."""
    return ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", str(media),
            "-t", f"{end - start:.3f}", "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:540",
            *(["-af", EVEN] if even else []),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-c:a", "aac", "-b:a", "96k",
            "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "-"]


def even_out(pcm):
    """16 kHz mono PCM with its loudness evened out (EVEN), here: the cut may have come
    from the other machine. The input unchanged if ffmpeg fails."""
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "s16le", "-ar", str(RATE),
                           "-ac", "1", "-i", "-", "-af", EVEN, "-f", "s16le", "-"],
                          input=pcm, capture_output=True)
    return done.stdout if done.returncode == 0 and done.stdout else pcm


def cut(media, start, end, track=None, host=None, timeout=60, shell="cmd", argv=None):
    """Bare 16 kHz mono s16le PCM of [start, end) from one stream: local, or over ssh
    to `host`, whose sshd runs commands in `shell` (see peer_host). `argv` replaces the
    ffmpeg command (video_argv), with the same failures.

    Raises a ClipError subclass that says which of the three usual failures it was,
    or `LookupError` when the stream does not exist (so the caller can fall back).
    """
    argv = argv or ffmpeg_argv(media, start, end, track)
    if host is None:
        if not Path(media).is_file():
            raise MediaAbsent(f"no media at {media}")
        run = argv
    else:
        # BatchMode: a password prompt would hang the request. stdin closed for the
        # same reason sync closes it (gitops.sync).
        run = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host,
               remote_command(argv, media, shell)]
    try:
        done = subprocess.run(run, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout)
    except FileNotFoundError as exc:
        raise (FfmpegMissing("ffmpeg is not installed here") if host is None else
               PeerUnreachable(f"no ssh client here: {exc}")) from exc
    except subprocess.TimeoutExpired as exc:
        if host is None:
            raise ClipError(f"ffmpeg here took over {timeout}s") from exc
        raise PeerUnreachable(f"{host} did not answer within {timeout}s") from exc
    if done.returncode == 0:
        return done.stdout
    err = done.stderr.decode("utf-8", "replace")
    low = err.lower()
    if "matches no streams" in low:
        raise LookupError(track)
    if host is not None and (done.returncode == 255 or any(s in low for s in UNREACHABLE)):
        raise PeerUnreachable(f"{host} is unreachable (asleep or off the tailnet?)")
    if "is not recognized as an internal or external command" in low or (
            host is not None and "command not found" in low):
        raise FfmpegMissing(f"ffmpeg is not installed on {host}")
    if "no such file or directory" in low or "cannot find the path" in low:
        raise MediaAbsent(f"no media at {media} on {host or 'this machine'}")
    raise ClipError(f"ffmpeg failed: {err.strip()[-400:]}")


def wav(pcm):
    """Bare PCM -> a WAV file with correct lengths."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return out.getvalue()


# --- the cache ------------------------------------------------------------------


STALE_TMP = 3600     # seconds: no clip takes this long to write


def private_dir(path):
    """mkdir -p, readable only by this user: clips and the index hold what was said."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


class Cache:
    """WAV files named by a hash of what they are, capped in total size.

    A hit bumps the file's mtime, and eviction removes the oldest mtime first, so it
    evicts the least recently used — atime cannot be trusted on macOS volumes.
    """

    def __init__(self, root=None, cap=DEFAULT_CAP):
        self.root = Path(root or os.environ.get("STENO_CLIP_CACHE")
                         or Path.home() / ".cache" / "steno" / "clips")
        self.cap = cap

    @staticmethod
    def key(identity, start, end, track):
        return hashlib.sha256(f"{identity}|{start:.3f}|{end:.3f}|{track}".encode()).hexdigest()

    def get(self, key):
        """(wav bytes, track actually used) or None."""
        for hit in self.root.glob(f"{key}.*.wav"):
            try:
                data = hit.read_bytes()
                os.utime(hit)
            except OSError:
                continue          # evicted by another request mid-read
            return data, hit.name.split(".")[1]
        return None

    def put(self, key, used, data):
        private_dir(self.root)
        path = self.root / f"{key}.{used}.wav"
        # A temp file of its own per call: two requests for one clip (threads share a
        # pid) each write their own, and whichever replace lands last wins.
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        try:
            os.replace(tmp, path)
        except OSError:
            # Windows refuses to replace a file another request has open: that
            # request already wrote these same bytes, so the clip is cached anyway.
            Path(tmp).unlink(missing_ok=True)
        self.evict(keep=path)

    def evict(self, keep=None):
        # A temp file left by a killed request is never replaced into place.
        stale = time.time() - STALE_TMP
        for p in self.root.glob("*.tmp"):
            try:
                if p.stat().st_mtime < stale:
                    p.unlink()
            except OSError:
                pass
        entries = []
        for p in self.root.glob("*.wav"):
            try:
                st = p.stat()
            except OSError:
                continue
            entries.append((st.st_mtime_ns, p.name, st.st_size, p))
        total = sum(e[2] for e in entries)
        for _, _, size, p in sorted(entries):
            if total <= self.cap:
                break
            if p == keep:
                continue
            p.unlink(missing_ok=True)
            total -= size


# --- the one entry point ----------------------------------------------------------


def find_record(repo, target):
    """A record .json (absolute, or relative to records/) or a catalogued media path
    -> its record under records/, or None. Nothing outside records/ is ever a record,
    and no path holds a NUL (the OS refuses one: it would raise, not be "not found")."""
    if "\x00" in str(target):
        return None
    target = Path(target)
    if target.suffix != ".json":
        record, status = locate(repo, target)
        return record if status == "ready" else None
    root = records_dir(repo)
    found = (root / target).resolve()
    if not found.is_relative_to(root.resolve()) or not found.is_file():
        return None
    return root / found.relative_to(root.resolve())


class NoVideo(ClipError):
    reason, http_status = "no-video", 404


def video(repo, target, start, end, cache=None, even=False):
    """MP4 bytes of a record's video from `start` to `end` seconds, cut where the media
    lives, like `clip`. NoVideo when the recording has no video stream."""
    if not 0 <= start < end or end - start > MAX_SECONDS:
        raise ValueError(f"need 0 <= start < end, at most {MAX_SECONDS}s apart")
    record = find_record(repo, target)
    if record is None:
        raise NoSuchRecord(f"no record for {target}")
    machine, media, identity = source(repo, record)
    host, shell = (None, "cmd") if machine == machine_id() else peer_host(repo, machine)
    cache = cache or Cache()
    key = cache.key(identity, start, end, "video-whole" + ("-even" if even else ""))
    hit = cache.get(key)
    if hit:
        return hit[0]
    try:
        data = cut(media, start, end, host=host, shell=shell, timeout=120,
                   argv=video_argv(media, start, end, even))
    except LookupError:
        raise NoVideo(f"{media} has no video") from None
    if not data:
        raise PastEnd(f"{media} has no video from {start:g}s: past its end")
    data = _whole(data)
    cache.put(key, "video", data)        # filed beside the audio clips; the key says video
    return data


def _whole(fragmented):
    """The same MP4 rewritten with its index first (`faststart`), so a player knows the
    clip's length at once. A fragmented stream (all a pipe from the other machine can carry)
    makes the browser discover it as it plays: 4 s, then 8, then 16."""
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "in.mp4", Path(tmp) / "out.mp4"
        src.write_bytes(fragmented)
        done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(src), "-c", "copy",
                               "-movflags", "+faststart", str(out)], capture_output=True)
        return out.read_bytes() if done.returncode == 0 and out.exists() else fragmented


def clip(repo, target, start, end, track="mix", cache=None, uncatalogued=False, even=False):
    """WAV bytes of a recording from `start` to `end` seconds, and the track they came
    from: (bytes, "mix"|"remote"|"mic").

    `target` is a record or a catalogued media path (see find_record). The record's
    machine decides where ffmpeg runs: here, or on that machine's `media_hosts` peer.
    `uncatalogued` also accepts any media file on this machine (the CLI does; the API,
    which anything on localhost can call, does not).
    """
    if track not in TRACKS:
        raise ValueError(f"track must be one of {', '.join(TRACKS)}")
    if not 0 <= start < end or end - start > MAX_SECONDS:
        raise ValueError(f"need 0 <= start < end, at most {MAX_SECONDS}s apart")
    record = find_record(repo, target)
    if record is not None:
        machine, media, identity = source(repo, record)
        host, shell = (None, "cmd") if machine == machine_id() else peer_host(repo, machine)
    elif uncatalogued and Path(target).is_file() and Path(target).suffix != ".json":
        st = Path(target).stat()
        media, host, shell = str(target), None, "cmd"
        identity = f"{Path(target).resolve()}|{st.st_size}|{st.st_mtime_ns}"
    else:
        raise NoSuchRecord(f"no record for {target}")

    cache = cache or Cache()
    key = cache.key(identity, start, end, track + ("-even" if even else ""))
    hit = cache.get(key)
    if hit:
        return hit
    used = track
    try:
        pcm = cut(media, start, end, f"a:{TRACKS[track]}", host, shell=shell)
    except LookupError:
        if track == "mix":
            raise ClipError(f"{media} has no audio") from None
        used = "mix"          # an older recording without the OBS track split
        pcm = cut(media, start, end, "a:0", host, shell=shell)
    if not pcm:
        # Never cached: the next request might be for a recording still growing.
        raise PastEnd(f"{media} has no audio from {start:g}s: past its end")
    data = wav(even_out(pcm) if even else pcm)
    cache.put(key, used, data)
    return data, used
