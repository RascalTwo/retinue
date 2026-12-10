"""git against the DATA repo: commits, the index-lock retry, sync and its health."""

import subprocess
import sys
import time
from pathlib import Path

from .paths import REPO, data_root
from .state import load_config, log

# The sweep and the sync are separate schedulable jobs sharing one data repo, so
# they will sooner or later run git at the same instant and one will lose the race
# for `.git/index.lock`. MultipleInstancesPolicy only stops a job overlapping
# ITSELF; nothing stops sweep overlapping sync. This stayed invisible while the
# PC's roots were unreadable and the sweep committed nothing - the moment they
# were fixed and it had thousands of records to flip, every sync collided.
LOCK_RETRIES = 12
LOCK_PAUSE = 0.5


def git(repo, *args, check=True):
    """Runs against the DATA repo, always. Every git operation here is a catalog
    operation - the records are what is committed, synced and logged. The code
    repo has one writer and is versioned by retinue, not by steno.

    Retries while the other job holds the index lock. Contention is brief - one
    commit of one small file - so waiting it out is right where failing is not.
    A stale lock from a killed process is NOT cleared here: deleting a lock some
    live process still owns is how a repo gets corrupted, so this gives up and
    lets the error surface instead.
    """
    attempt = 0
    while True:
        done = subprocess.run(["git", "-C", str(data_root(repo)), *args],
                              capture_output=True, text=True)
        attempt += 1
        if (done.returncode == 0 or "index.lock" not in (done.stderr or "")
                or attempt == LOCK_RETRIES):
            break
        time.sleep(LOCK_PAUSE * attempt)
    if check and done.returncode != 0:
        raise subprocess.CalledProcessError(done.returncode, done.args,
                                            done.stdout, done.stderr)
    return done


def commit(repo, path, message):
    """Commit exactly `path` (one path or several) and return the new commit's sha, or
    None when they held no change.

    One commit per record. Records are separate files, so the two machines never contend
    on the same one and git reconciles them without conflict. Several paths move together
    when they must — a record and this machine's hash index, or a review's labels and
    profiles — because splitting them risks an index that points at nothing.

    Only the caller's paths, never the whole index: the sweep, a review commit and a
    rename run in separate processes, and committing the index would take another
    writer's staged files into this commit under this message.
    """
    root = data_root(repo)
    # A path that is gone is a deletion to stage if git tracks it, and nothing at all if
    # not: `git add` refuses a pathspec matching nothing, so leave those out.
    paths = [str(p) for p in ([path] if isinstance(path, (str, Path)) else path)
             if (root / p).exists() or git(repo, "ls-files", "--error-unmatch", "--",
                                            str(p), check=False).returncode == 0]
    if not paths:
        return None
    git(repo, "add", "--", *paths)
    # Ask git whether anything is staged rather than parsing its output: `-q`
    # suppresses the "nothing to commit" message, so matching on that text made
    # an empty commit indistinguishable from a real failure.
    if git(repo, "diff", "--cached", "--quiet", "--", *paths, check=False).returncode == 0:
        return None
    done = git(repo, "commit", "-q", "-m", message, "--", *paths, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"git commit failed: {(done.stderr or done.stdout).strip()}")
    return git(repo, "rev-parse", "HEAD").stdout.strip()


# A peer that is asleep, off, or off-tailnet is the normal case, not an error.
# These are the git/ssh phrasings for "could not reach the other end"; anything
# else is a real failure and must be loud.
UNREACHABLE = ("could not resolve", "connection refused", "connection timed out",
               "connection closed", "no route to host", "operation timed out",
               "network is unreachable", "connection reset", "port 22",
               "kex_exchange_identification", "broken pipe")


def _git(repo, *arguments):
    """Sync/health half of the same rule as git(): the DATA repo, always."""
    return subprocess.run(["git", "-C", str(data_root(repo)), *arguments],
                          capture_output=True, text=True, timeout=300)


def _unreachable(done):
    return any(sign in (done.stderr + done.stdout).lower() for sign in UNREACHABLE)


def _git_file(repo, name):
    """A file in the DATA repo's git dir, wherever that is (a worktree, a bare-backed
    clone): `git rev-parse --git-path`, never `<code dir>/.git`."""
    done = _git(repo, "rev-parse", "--git-path", name)
    where = Path(done.stdout.strip()) if done.returncode == 0 else Path(".git", name)
    return where if where.is_absolute() else data_root(repo) / where


def wedged(repo):
    """Is the repo stuck mid-merge with unresolved paths?

    This is the worst state steno can reach, because it is not confined to sync:
    git refuses to commit anything while paths are unmerged, so the daemon stops
    recording transcripts entirely. And since steno's only memory of "handled" is
    whether a record exists, it would re-transcribe the same file every 60 seconds
    forever, producing nothing. Never leave the repo in this state.
    """
    if _git_file(repo, "MERGE_HEAD").exists():
        return True
    return bool(_git(repo, "ls-files", "--unmerged").stdout.strip())


def unwedge(repo, why):
    """Restore a clean tree. Loses no work — both sides are still committed."""
    log(f"REPO WEDGED ({why}) — the daemon cannot commit while merging. Aborting the merge.")
    if _git(repo, "merge", "--abort").returncode != 0 and wedged(repo):
        print("steno sync: could not abort the merge. Records cannot be committed "
              "until this is resolved by hand in " + str(repo), file=sys.stderr)
        return False
    log("recovered — working tree is clean again, the sweep can commit")
    return True


# The merge rules the data repo needs (`.stenoignore merge=union`: both machines append to
# it), shipped with the code: the data repo may carry no .gitattributes of its own, and a
# pull without them turns two machines' ignores into a conflict that wedges sync.
ATTRIBUTES = REPO / ".gitattributes"


def _leg(repo, phase):
    return (_git(repo, "-c", f"core.attributesFile={ATTRIBUTES}", "pull", "--no-rebase",
                 "--no-edit", "origin", "main")
            if phase == "pull" else _git(repo, "push", "origin", "main"))


def _settle(repo, phase):
    """Run one leg. None when it succeeded; else sync's exit code (0 when the peer is
    merely unreachable). A conflicted pull is undone, never left for the daemon."""
    done = _leg(repo, phase)
    if done.returncode == 0:
        return None
    if _unreachable(done):
        # Every 5 minutes forever, so say it once and quietly.
        log(f"{phase}: peer unreachable, will try again next cycle")
        return 0
    # A conflicting pull leaves unmerged paths behind. Undo it rather than handing the
    # daemon a repo it cannot commit to; the divergence is still there to retry, and now
    # a human can see why in the error below.
    if wedged(repo):
        unwedge(repo, f"{phase} conflicted")
    print(f"steno sync: {phase} failed\n{done.stderr.strip()}", file=sys.stderr)
    return 1


def sync(repo=REPO):
    """Reconcile this machine with the bare repo, and drive the peer if configured.

    Returns the process exit code: 0 synced (or the peer is simply unreachable),
    1 a real failure.

    Deliberately NOT part of the sweep. The scheduler will not start a second
    sweep while one is running, so putting network I/O on that path means a
    stalled connection stops transcription entirely — the same shape as the
    launchd hang and the wedged transcribe call. This runs on its own timer, and
    if it hangs, recordings still get transcribed.

    `sync_peer` makes this machine responsible for the other one too: it runs
    `steno sync` there over SSH. Only the always-on machine should carry it —
    a laptop cannot drive a schedule it sleeps through.
    """
    if _git(repo, "remote", "get-url", "origin").returncode != 0:
        print("no 'origin' remote — see docs/ROLLOUT.md step 3", file=sys.stderr)
        return 1

    # Left over from a previous cycle, or from a human. Clear it before anything
    # else: while this persists nothing can be committed on this machine.
    if wedged(repo) and not unwedge(repo, "found at start of sync"):
        return 1

    for phase in ("pull", "push"):
        failed = _settle(repo, phase)
        if failed is not None:
            return failed

    peer = load_config(repo).get("sync_peer")
    if peer:
        driven = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20",
             peer["host"], peer["command"]],
            # stdin MUST be closed. ssh forwards its stdin to the remote command,
            # and capture_output leaves stdin inherited — so when the daemon runs
            # under a scheduler whose stdin never closes, ssh waits on it forever.
            # The identical command finishes in seconds from a terminal.
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=peer.get("timeout_seconds", 600))
        if driven.returncode != 0:
            # A sleeping laptop is the normal case, not a fault.
            if _unreachable(driven) or not driven.stderr.strip():
                log("peer asleep or unreachable — it will be caught up next cycle")
            else:
                print(f"steno sync: driving {peer['host']} failed\n"
                      f"{driven.stderr.strip()}", file=sys.stderr)
                return 1
        else:
            # The peer just pushed its own commits to the bare repo; collect them
            # now so one cycle converges instead of leaving them a cycle behind.
            log(f"drove {peer['host']}: {driven.stdout.strip() or 'ok'}")
            failed = _settle(repo, "pull")
            if failed is not None:
                return failed

    ahead = _git(repo, "rev-list", "--count", "origin/main..HEAD").stdout.strip()
    log(f"synced — {'nothing to send' if ahead == '0' else ahead + ' unsent'}")
    return 0



def sync_health(repo):
    """One line on whether this machine is still talking to the other.

    Derived from git itself rather than bookkeeping, so it cannot drift and needs
    no writer: FETCH_HEAD's mtime is when a sync last reached us, and unsent
    counts the records still only on this machine. The Mac runs no sync job at
    all, so without this a sync wedged for days looks exactly like a healthy one.
    """
    if wedged(repo):
        return "WEDGED — mid-merge, nothing can be committed. Run `steno sync`"
    if _git(repo, "remote", "get-url", "origin").returncode != 0:
        return "no remote configured"
    fetched = _git_file(repo, "FETCH_HEAD")
    if not fetched.exists():
        return "never synced"
    age = time.time() - fetched.stat().st_mtime
    unsent = _git(repo, "rev-list", "--count", "origin/main..HEAD").stdout.strip() or "?"
    when = (f"{int(age / 3600)}h ago" if age >= 3600 else f"{int(age / 60)}m ago")
    # The PC drives every 5 minutes, so anything past an hour means it stopped.
    alarm = "  ** STALE — the PC should sync every 5m **" if age > 3600 else ""
    return f"last {when}, {unsent} record(s) not yet sent{alarm}"

