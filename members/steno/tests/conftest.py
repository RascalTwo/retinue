"""The tests build throwaway repos with `git -C <tmp>`, but git exports GIT_DIR,
GIT_INDEX_FILE and friends to hooks, and those beat -C. Run from the pre-commit
hook, every test commit, checkout and `git config` landed in the real retinue repo
(2026-09-25). Dropping them here makes the suite safe however it is launched.

`git commit` also exports GIT_AUTHOR_NAME/EMAIL/DATE to its hooks, which beat each
temp repo's own user.name — so under the hook every test commit was authored by
whoever was committing, at one frozen date. Those go too."""

import os
import subprocess

for var in subprocess.run(["git", "rev-parse", "--local-env-vars"],
                          capture_output=True, text=True, check=True).stdout.split():
    os.environ.pop(var, None)
for var in [v for v in os.environ if v.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))]:
    os.environ.pop(var, None)

# The same trap for the catalog: STENO_DATA would point every temp repo's records/,
# progress/ and commits at the live data repo.
os.environ.pop("STENO_DATA", None)

# And for review sessions: the default lives in ~/.steno/review, where a test's session
# would block (or be committed into) the user's real one. Tests that care set their own.
import tempfile  # noqa: E402

os.environ["STENO_REVIEW_DIR"] = tempfile.mkdtemp(prefix="steno-review-")
# Caches too: the search index and clip cache default under ~/.cache/steno.
os.environ["STENO_INDEX_DIR"] = tempfile.mkdtemp(prefix="steno-index-")
os.environ["STENO_CLIP_CACHE"] = tempfile.mkdtemp(prefix="steno-clips-")
# Deleting media moves it to the Trash on macOS: a temp one, never the user's ~/.Trash.
os.environ["STENO_TRASH"] = tempfile.mkdtemp(prefix="steno-trash-")
# Failure logs default under ~/.steno/failures.
os.environ["STENO_FAILURE_DIR"] = tempfile.mkdtemp(prefix="steno-failures-")
# DiariZen's cached turns default under ~/.steno/voices.
os.environ["STENO_VOICES_DIR"] = tempfile.mkdtemp(prefix="steno-voices-")


# --- shared fixtures -------------------------------------------------------------

import pytest  # noqa: E402


@pytest.fixture
def swept(tmp_path):
    """A repo with one transcribed recording and one still queued behind --limit."""
    from test_sweep import build_repo, make_playable
    import steno

    media = tmp_path / "media"
    media.mkdir()
    repo = build_repo(tmp_path, [media])
    make_playable(media / "a.mp4")
    make_playable(media / "b.mp4")
    assert steno.sweep(repo, limit=1) == 1
    return repo, media
