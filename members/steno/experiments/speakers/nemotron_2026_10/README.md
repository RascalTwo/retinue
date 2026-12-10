# Nemotron 3 Diarization vs DiariZen, 2026-10-30

Question: could NVIDIA's Nemotron 3 Diarization (`nvidia/Nemotron-3-Diarization`, about 100M params, OpenMDW-1.1, released 2026-09-23) replace DiariZen in the voice pass?

**Answer: no.** It is about 30x faster and lighter than DiariZen on the Mac and licensed for commercial use, but 38x as much speech would be misnamed, and it cannot exceed 8 speakers.

## Setup

Same harness, data and scorer as [the October bake-off](../bakeoff_2026_10/README.md): the three tuning meetings mixed to 16 kHz mono, and `score_system.py nemotron <out>` unchanged. The sealed meetings were not read. NeMo's `diarize()` with the model's default offline config; there are no clustering knobs to sweep.

The model needs NeMo Speech from source. The released `nemo-toolkit` 3.0.0 refuses its `rope` attention. This run used `NVIDIA-NeMo/Speech` main at `a837f4e`, Python 3.12, torch 2.15, on the Mac's MPS with `PYTORCH_ENABLE_MPS_FALLBACK=1`. Outputs are in `~/.steno/scratch/speakers/nemotron/out/`.

## Results

| meeting | people | Nemotron groups | Nemotron misattributable | DiariZen misattributable | Nemotron impure (≥5%) |
|---|---|---|---|---|---|
| 05-28 | 4 | 4 | 5.4 s (0.19%) | 3.0 s | 0 |
| 07-23 | 9 | 8 (at the cap) | 196 s (6.3%) | 5.4 s | 4 |
| 07-30 | 7 | 7 | 261 s (6.4%) | 3.4 s | 1 |
| **pooled** | 20 | 19 | **463 s (4.6%)** | **12 s (0.12%)** | **5** (DiariZen 0) |

The DER of 0.26 compares with DiariZen's 0.19. The library made 9 confident suggestions, all right, and named 0 of 3 strangers, but it skipped the 5 impure groups.

- **The 8-speaker cap is a hard limit, and steno's meetings reach it.** 07-23 had 9 people, so two had to share a group.
- **The cap does not explain 07-30.** That meeting had 7 people, under the cap, and still had 261 s misattributable. My guess, which I have not tested, is that the offline mode's chunked speaker cache loses track of who is who across a 90-minute recording.
- On the 4-person meeting it is close to DiariZen.

## Cost (Mac, M3 Pro, MPS)

| | time for 3.4 h of audio | peak memory |
|---|---|---|
| Nemotron | 114 s (about 34 s per recording-hour) | 2.3 GB RSS |
| DiariZen (from SPEAKERS.md) | about 12 min per recording-hour | 7.6 GB |

## Verdict

Keep DiariZen. Nemotron makes groups that look tidy, about one per person, while hiding two people in one. That is the failure review is worst at catching: 2 spread clips caught only 63% of its 5 impure groups, and DiariZen's default had no impure group to catch. Look again if NVIDIA lifts the 8-speaker cap or fixes long-recording drift.
