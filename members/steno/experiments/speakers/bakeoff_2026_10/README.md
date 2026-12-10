# Diarizer bake-off, 2026-10-16

Question: which local diarizer splits one recording into voice groups that are each one person, so a reviewer can name a whole group with one key? And how many clips must the reviewer hear to catch a group that is secretly two people?

## Setup

- **Worst case on purpose:** all audio mixed to 16 kHz mono. No mic-track hint, no video, no roster, no cloud.
- **Data:** the gold set in `~/.scratch/steno-golden`, tuning meetings only: 2026-05-28, 07-23, 07-30. That is 3.4 h of audio, 20 speaker-meetings and 10,032 s of scored speech. The sealed meetings 06-04 and 07-02 were never read (`common.load_meeting` asserts it).
- **Ground truth:** Gemini's speaker labels aligned to Parakeet segments. Only clean segments are scored: at least 1 s long and at least 80% one speaker. Overlapping speech is therefore under-represented, and that is exactly where errors live (see Spot-check).
- **Scoring (`common.py`):** each scored segment joins the system group it overlaps most. *Misattributable seconds* is the speech that would get the wrong name if every group were confirmed as its majority speaker. This is the headline number.

## Results (pooled over the 3 meetings; full sweep in `results.md`)

| system | setting | groups | groups / person | misattributable | impure groups (≥5%) | library right / wrong | strangers named | DER |
|---|---|---|---|---|---|---|---|---|
| baseline (ERes2Net + AHC) | tau=0.5 | 165 | 8.2 | 8 s (0.07%) | 1 | 12 / 0 | 0 of 5 | 0.04 |
| **DiariZen** | **vbx_default** | **21** | **1.1** | **12 s (0.12%)** | **0** | **12 / 0** | **0 of 5** | 0.19 |
| DiariZen | vbx_fa0.2 (over-splits) | 68 | 3.4 | 14 s (0.14%) | 1 | 17 / 0 | 0 of 5 | 0.25 |
| VibeVoice-ASR 7B (NF4, 20-min chunks) | — | 62 | 3.1 | 101 s (1.0%) | 4 | 36 / 0 | 0 of 11 | 0.52 |
| pyannote community-1 | — | not run | | | | | | |

- **Library** uses leave-one-meeting-out enrollment and the proposed top-3-mean ≥ 0.63, margin ≥ 0.15 rule. It made zero wrong confident suggestions in every system and setting, and named zero of the stranger groups.
- **VibeVoice's groups are per 20-minute chunk.** Speaker ids don't carry across chunks, which inflates its group count. Its impurity is real, though: 4 groups and 101 s.
- **pyannote was dropped.** It is gated on Hugging Face and no token exists. It also shares DiariZen's embedder (WeSpeaker ResNet34-LM) and VBx clustering, and DiariZen swaps in a stronger WavLM-Large segmenter. Not measured here.

## How many clips to play per group (`catch.md`)

Rows are impure groups pooled over every setting; a group counts as caught if the sample contains its minority speaker.

| system | impure groups | k=3 random / spread | k=5 random / spread |
|---|---|---|---|
| baseline | 28 | 87% / 98% | 94% / **100%** |
| DiariZen | 27 | 66% / 93% | 79% / **100%** |
| VibeVoice | 4 | 38% / 78% | 57% / 79% |

*Spread* means farthest-point sampling over ERes2Net embeddings, plus spread in time. Always use spread sampling over random. **5 spread clips** caught every impure baseline and DiariZen group.

## Spot-check: DiariZen vbx_default's only errors

All 4 misattributed segments are short (1.4–5.4 s) and sit at a turn change or in crosstalk:
- 05-28 3209 s, "And I'll miss you too": a quick reply that landed in the other speaker's group.
- 07-23 1485 s, "Yeah, that all makes sense": spoken over another speaker.
- 07-30 4649 s, "So that's [a name] not here": ambiguous. Gemini may be wrong here.
- 07-30 5055 s, "Audit, audit, audit": crosstalk.

⇒ **Rule:** a short segment (under ~3 s) or one overlapping a group boundary never takes its group's name automatically. It goes to review on its own.

## Cost

| system | where | time per recording-hour | peak VRAM |
|---|---|---|---|
| baseline | Mac CPU | seconds, once embeddings exist | — |
| DiariZen | home PC, CUDA, batch 32 | ~2.5–7.5 min | 11.8–12.2 GB |
| VibeVoice NF4 | home PC, CUDA | ~10–14 min | 11.7 GB in 20-min chunks; 17.3 GB in one pass, which spilled past 16 GB and caused GPU resets during a game |

**Any GPU job on the home PC needs three guards:** start only when idle, a hard VRAM cap (or a smaller batch), and a kill-on-game watchdog (`vv_guarded.ps1` is the pattern).

## Recommendation

**DiariZen, default VBx settings,** feeding the per-recording review queue:
- about 7 groups per meeting, almost exactly one per person;
- 0.12% misattributable speech, all of it short or overlapping segments that the rule above sends to review;
- 5 spread clips per group, so about 35 clips per meeting;
- the voice library pre-fills names.

The baseline is a little purer but splits each person into about 8 groups, which is 8x the review. VibeVoice is about 8x less pure and its errors are harder to catch by sampling.

**Caveats:** 3 meetings is small, Gemini's labels can be wrong, and overlapping speech is under-scored. DiariZen's weights are CC BY-NC 4.0: fine for personal use, not for anything sold. Untested: DiariZen on the Mac (MPS) or at a smaller batch size. Both would avoid the home PC's GPU contention.

## Files

`common.py` (loading, scoring, sampling, library), `baseline.py`, `run_diarizen.py`, `run_vibevoice.py`, `score_system.py`, `make_table.py`, `catch_table.py`. Outputs are under `~/.steno/scratch/speakers/bakeoff_2026_10/` (`dz_out/`, `vv_out20/`, `vv_meta20/`). Home PC copies are in the folder the `.ps1` scripts read from `BAKEOFF_DIR`.
