# Speaker gold set, 2026-10-01

Five Google Meet recordings of a weekly demo where everyone joined from their own device, so Google's transcript knows who spoke. Gemini's speaker labels, aligned to steno's Parakeet segments, are the answer key.

| role | meetings |
|---|---|
| tuning | 2026-05-28, 2026-07-23, 2026-07-30 |
| **sealed** (one-time final test, never tune on it) | **2026-06-04, 2026-07-02** |

On 07-30, two speakers share one device, so their lines are never scored. Their names are private: the scripts read them from `~/.scratch/steno-golden/speakers.json` (`{"same_device": [["name", "name"]]}`) and fail if it is missing.

These are the scripts only. The data (Drive `.mp4`s, Gemini transcripts, aligned labels, embeddings: `meet/ gemini/ gt/ gtm/ rec/ emb/ results/`) stays in `~/.scratch/steno-golden/` and is not in git. `fetch.sh` re-downloads the recordings from Drive with rclone, reading the Drive file ids from `~/.scratch/steno-golden/drive-ids.txt` (`date:id` per line). The script that aligned Gemini to Parakeet into `gt/` was not saved in that folder.

| script | what |
|---|---|
| `embed_all.py` | ERes2Net embedding of every segment of at least 1 s, all five meetings, into `emb/*.npz` |
| `eval_baseline_lib.py` | loading the gold set, leave-one-meeting-out over the tuning meetings |
| `eval_methods.py`, `eval_thresholds.py` | scoring rules (top-3 mean, margin) and their thresholds: where the library's suggestion rule came from |
| `eval_unknown.py`, `eval_unknown2.py` | unenrolled voices: unknown-voice grouping |
| `eval_curve_drift.py` | enrollment size and age |

Scripts expect to be run from `~/retinue/members/steno` with `uv run python`. They read paths under `~/.scratch/steno-golden`.

The diarizer bake-off that builds on this set is in `../bakeoff_2026_10/`.
