# Sealed test, 2026-10-18

The one-time test of the shipped speaker pipeline on the two gold meetings never tuned on, 2026-06-04 and 2026-07-02 (see `../goldset_2026_10/README.md`). Run once, with the code at c78c36a, on the Mac (MPS) by `run.py`: steno's own `voices.mono_wav`, `voices.diarize` and `voices.group` on each meeting's Parakeet transcript, scored as the bake-off scored the tuning meetings (clean segments only: at least 1 s and at least 80% one speaker). Rule: suggest at top-3 mean 0.63, lead 0.15; a line a second group covers 10% of is reviewed alone. Raw output: `~/.agents/state/steno-sealed-test/results.json` (not in git).

| | 06-04 | 07-02 |
|---|---|---|
| audio | 87 min | 66 min |
| people (scored) | 5 | 7 |
| groups | 6 | 7 |
| scored speech | 4,576 s | 3,622 s |
| misattributable speech | **0 s** | **0 s** |
| groups with any second person | 0 | 0 |
| lines sent to review alone (crosstalk) | 116 of 859 (13.5%) | 42 of 557 (7.5%) |
| suggestions, live library (Joseph's reviews) | 4 of 4 known people named, all right; 2 stranger groups, none named | 5 of 5 known named, all right; 2 strangers, none named |
| suggestions, library from the tuning meetings | 4 of 4, all right; 2 strangers, none named | 6 of 6, all right; 1 stranger, not named |

The only split: on 06-04 Manish Pareek got a second group holding 1 s of scored speech. Every other person was exactly one group.

So on unseen meetings the pipeline did as well as on the tuning set or better (0.12% misattributable there, 0% here), and named no one wrongly. It holds for the clean segments the gold set can score: overlapping speech is under-scored, which is where the tuning set's few errors were and what the review-alone rule covers. Both meetings are Google Meet calls with one person per device, and two meetings is small. 06-04 sent 13.5% of its lines to review alone, more than the tuning set's 7.7%.

These meetings are no longer sealed: do not tune on them, and do not quote a later run on them as an unseen test.
