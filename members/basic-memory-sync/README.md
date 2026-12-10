# Basic Memory sync

Two local Basic Memory folders remain usable offline. Each device commits its
own edits on a device branch (`pc` or `mac`) and pushes that branch to the PC's
bare Git repository. The PC's scheduled coordinator is the only writer to
`main`; it merges both device branches in a temporary Git worktree and publishes
the result. A process lock makes overlapping coordinator runs wait for the next
tick. When a client can fast-forward its device branch to `main`, it does so;
otherwise it keeps its local commits and retries later.

On a same-note conflict, the PC asks its local Ollama model for a merged Markdown
fragment. The proposal is accepted only when it includes the exact text from
both conflicting versions and a `Needs review` heading. Otherwise the script
inserts both exact versions under `Needs review` itself. Git conflict markers
stay in the temporary worktree and never enter either Basic Memory library.
Source commits remain in Git throughout.

## Runtime

The script uses Python's standard library and Git. The PC also needs its local
Ollama service and configured model. `--mode client` runs on either device;
`--mode pc-cycle` runs the PC client first, then the coordinator. Both clients
can commit while the peer is offline. Git transport failures leave local commits
in place for the next five-minute cycle.

Each config is local to its machine and contains:

```json
{
  "repo": "/path/to/live/basic-memory",
  "device": "mac",
  "remote": "origin",
  "log": "/path/to/basic-memory-sync.log"
}
```

The PC config additionally sets `coordinator_repo` to a separate clone checked
out on `main`, `staging` to a temporary directory outside both memory folders,
`lock` to a stable path, and optionally `ollama_url` and `model`. The live PC
library is on branch `pc`; the coordinator clone is not opened by Basic Memory.
The Mac library is on branch `mac`. All three clones use the PC bare repository
as `origin`; seed its `main`, `pc`, and `mac` refs at the same baseline commit.

## First-time setup and recovery

1. Back up both folders, including untracked files. Keep Basic Memory's SQLite
   index and cache local; only Markdown and other intentional library files are
   versioned.
2. Choose a baseline that contains both machines' existing notes, then create
   the bare repository and seed `main`, `pc`, and `mac` from that baseline.
   Set the Windows bare repo's receive-pack wrapper as required by your PC's
   SSH setup. Configure the Mac remote to use the PC's upload-pack and
   receive-pack wrapper scripts (`.cmd` files that run the git command on the PC).
3. Put the PC live clone on `pc`, the Mac clone on `mac`, and a second PC clone
   on `main`. Set a machine-specific Git author in each clone.
4. Run `python sync.py --config <local-config> --mode pc-cycle` on the PC, then
   `python3 sync.py --config <local-config> --mode client` on the Mac. Confirm
   both clients can fast-forward before registering the five-minute tasks.
5. On a failed model merge, both device branches remain intact and the
   deterministic fallback preserves the competing text in a review-marked note.
   For non-Markdown conflicts, the coordinator stops without publishing; resolve
   them manually in a staging clone, then retry.

Do not force-push device branches or `main`, and do not run the coordinator from
either live memory folder. A normal client sync never resolves conflicts.

## Verification

Run `python3 -m unittest discover -s tests -v`. The journey tests use real local
bare and working Git repositories, cover simultaneous same-note edits and an
offline client, and verify that a model response that drops a claim is rejected.
