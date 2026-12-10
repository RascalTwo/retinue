# steno — who said what

Transcripts say *what* was said; this adds *who*. In one line: **a machine groups the voices, a person names them.** Nothing automatic ever writes a name, so a misattribution can only come from review, and review is built to catch one. What the library recognises on its own is shown, marked as a guess, and never counts as a name.

1. [Voice groups](#voice-groups): DiariZen sorts one recording's speech into voices, and the voice library suggests a name for each.
2. [Review](#review): a person hears a few clips of each voice and names it with one key.
3. [The voice library](#the-voice-library): the clips a person heard and named, which suggest names next time.
4. [On-screen hints](#on-screen-hints): for a voice the library can't name, the name the call highlights on screen.
5. [Probable names](#probable-names): the library's or the screen's guess, in the output, for a voice nobody has named.

## Voice groups

The voice pass (`steno voices`, `steno/voices.py`):

1. Every audio track is mixed to one 16 kHz mono channel. There are no video names, no mic rule and no calendar hints; Joseph chose to take the problem at its hardest.
2. **DiariZen** sorts the recording's speech into voice groups.
3. The voice library *suggests* a name per group.
4. A human names each group in review.

**The pass never writes a `speaker`.** So a misattribution can only come from review, and review is built to catch one.

**Why DiariZen.** It won a bake-off on the gold set: five Meet recordings of a weekly demo where everyone joined from their own device. It was scored on the three tuning meetings, mixed to mono (experiments/speakers/bakeoff_2026_10):

| | groups per meeting | speech that would be misnamed if every group were confirmed as its majority voice | groups mixing two people (≥5%) |
|---|---|---|---|
| ERes2Net voiceprints clustered (the earlier approach) | ~55 (8 per person) | 0.07% | 1 |
| **DiariZen, default VBx** | **~7 (1.05 per person)** | **0.12%** | **0** |
| VibeVoice-ASR 7B | ~21 (chunked) | 1.0% | 4 |
| Nemotron 3 Diarization (2026-10-30, [run](../experiments/speakers/nemotron_2026_10/README.md)) | ~6 (capped at 8 speakers) | 4.6% | 5 |

pyannote community-1 was not run. It is gated, and DiariZen shares its WeSpeaker embedder and VBx clustering while swapping in a WavLM-Large segmenter.

**The sealed test** (2026-10-18, run once, [results](../experiments/speakers/sealed_2026_10/README.md)): the shipped pipeline on the two gold meetings never tuned on gave 13 groups for 12 people, 0 s of 8,198 s scored speech misattributable, and 9 of 9 known people suggested right with no stranger named. Those two meetings are no longer unseen.

**What the record gets.** These fields are never rendered, and formats ignore them:

- `segment.voice_group`: `V1`, `V2`… within this recording. V1 has the most speech. A group is "the same voice", not a person.
- `segment.voice_alone: true`: review this line on its own; it does not take its group's name. It is set where a second group covers ≥10% of the line: crosstalk, or a turn change inside the line. On the gold set this flags 7.7% of lines and catches all 4 misattributed ones (a 20% line also caught them, at 4.0%). Flagging every line under 3 s as well sent 31% of lines to one-by-one review, and 47% of a real 61-minute meeting, for no extra catch.
- `voice_groups.<V>`:
  - `segments` and `seconds`, which exclude lines reviewed alone;
  - `clips`: up to 5 segment indices, farthest apart in voice and in time. Five spread clips caught every impure gold-set group; five random ones caught 79%.
  - `suggestion: {name, score, margin}`, when the library is sure. The rule is the mean of a person's 3 nearest voiceprints ≥ 0.63, with a lead of ≥ 0.15 over the next person. Top-3 means a 100-clip profile gives a stranger no extra chances. On the gold set it made 0 wrong suggestions and named 0 of the strangers. One enrolled person has no runner-up, so never gets a suggestion.
- `voice_pass: {method, at, groups}`: the pass ran. It is refused again unless `--force`.

**Where it runs:** on the machine that has the recording, like transcription.

| | device | 54-min meeting | GPU memory |
|---|---|---|---|
| PC | CUDA, batch 8 | 100 s | 3.2 GB under `gpu_share` 0.4 |
| Mac | MPS, batch 8 | 12 min | 7.6 GB under the same cap |
| Mac | CPU, batch 2 | ~50 min | 2.6 GB RAM |

On CUDA the cap is `torch.cuda.set_per_process_memory_fraction`, and on MPS the watermark ratios. Past it, the run raises instead of spilling past the card. VibeVoice's 17 GB spill reset the PC's GPU mid-game.

**Setup.** DiariZen needs torch and its own Python, so `workers/diarize.py` runs as a subprocess. Machine config:

```json
"diarizen": {"python": "/path/to/venv/bin/python", "device": "cuda", "batch": 8, "gpu_share": 0.4,
             "yield_to": ["*steamapps*", "*Epic Games*"]}
```

`yield_to` holds globs over running programs' paths. A match means DiariZen never starts, and a match appearing mid-run kills it within 10 s; the pass pauses and the next sweep tries again. The PC needs it, because a game and DiariZen must not share its GPU.

**In the sweep.** The `speaker-diarization` gear runs it: `steno gear speaker-diarization off|normal|turbo`, checked before every recording. It runs only where config has `"diarizen"`, one recording per sweep, newest first, after transcription. A recording DiariZen fails on is set aside in `.steno-state.json` → `voices_failed` and not retried every sweep (`steno retry` does not clear it). That way a GPU job can't loop every minute.

Install, Python 3.10, from a clone of BUTSpeechFIT/DiariZen with `--recurse-submodules`:

1. Create the venv: `uv venv --python 3.10 <venv>`.
2. **Mac:** install `torch==2.5.1 torchaudio==2.5.1 numpy==1.26.4 scipy==1.13.1`.
   - Pin all four, or a later step drags torch to 2.14, and its torchaudio lacks `AudioMetaData`.
   - The torch 2.1.1 that DiariZen pins cannot run its models on MPS.
   - scipy ≥ 1.14 wheels fail to load on this macOS.
3. **PC:** install `torch==2.1.1 torchaudio==2.1.1` from the cu121 index.
4. Install DiariZen's requirements. On the Mac, drop `onnxruntime-gpu`, `jupyterlab` and `pesq`, and use `experiments/speakers/diarizen_gpu_safe/req-mac.txt`.
5. Then `pip install -e .`, and `pip install -e .` again in `pyannote-audio/`.

The first run downloads the checkpoint (CC BY-NC 4.0: personal use only).

## Review

`steno ui` → **Review** lists the recordings with voices to name. `steno review start <record>` is the CLI's way in. One recording is one session: decisions land in `~/.steno/review/session.json` (outside the data repo, rewritten on every answer), and **Done** (`steno review commit`) applies them all as **one git commit** into this machine's overlay, `labels/<machine>.json`. **Discard** drops the session; the catalog never saw it.

A session holds:

- **one card per voice**, with its clips, which play in turn. Keys: 1–5 plays one clip, Space plays or pauses, M picks the track, C adds 2 s either side, V shows the video, E evens out the volume (on by default: a room recording swinging from near voices to far ones comes out level; `?even=true` on the clip routes).
  - **G** names one person nobody knows yet "Unnamed voice Agnes", then Boris, Clara… (the next unused, never reused; numbers after fifty). It is a real person in the library, so they are suggested when they turn up elsewhere, and People → Rename gives them their real name everywhere later.
  - **Y** confirms the suggestion (or the name in the box), **R** goes to the box to type a name, **X** means a person nobody can name (marked done, never asked again, never enrolled), and **N** means not a person (music, noise, a video playing).
  - **Not in this recording** beside a suggestion leaves that person out of every suggestion for the rest of the review (listed above the card, × puts them back). It is a hint for suggesting, never a decision about a line.
  - The suggestion is the best guess however weak. "Sounds like" is sure enough for **Y**. "Closest match" is weak: it is pre-typed into the name box, greyed and marked "listen first". **Y** takes the confident one; with none, it takes whatever is in the box. It matches the voice library plus every voice named earlier in the same review, before Done. Same-recording voices use a lower floor (0.50, lead 0.15), which made 0 wrong suggestions out of 16 on Joseph's first 22 named lines.
  - **S** is "mixed voices": the voice splits into its lines, each its own decision.
- **then the overlapping lines** (`voice_alone`), one card each. These are optional: one left alone stays unnamed, which is never wrong, only less complete. In fast conversation most lines hold two voices (a speaker change every 1.2 s against 5.6 s lines on one 38-minute lunch chat), and no line-level rule names them safely.

**Naming a voice labels every line it holds.** Only the clips the reviewer heard become voiceprints. The other lines carry `via: "group"` and never enrol, and `review enrol-deferred` skips them too. A voice name keeps the library's suggestion as `prior`, the pair a suggestion's precision is measured on.

**Enrolment reads the all-track mix**, the same audio the groups came from: here with ffmpeg, or from the other machine over ssh (`media_hosts`; OBS's first track is already the mix). Without the model or the media, the labels still commit and the voiceprints come back as `not_enrolled`; `steno review enrol-deferred` (or People → Deferred enrolments) takes them later.

**Changing answers.** During a review, go back (← or K) and answer again; the latest answer wins. After Done, name any line again from its transcript: a person's correction replaces the earlier label. **Reset names** (Review's list, or `steno review reset <record>`) takes back every name this machine gave a recording, and the voiceprints it took from it, in one commit. Its voices stay grouped and are all to name again; another machine's names stay. A recording that moved to the other machine resets the same way: the names it carried over and the voiceprints taken before the move go too.

A line can also be named from its transcript (the Transcript screen, or `steno review rename <record>#<index> NAME`): it joins the open session, or opens one.

A typed name that matches a known one, ignoring case, spacing, punctuation and order ("Rick Roe" is "Roe, Rick"), becomes that spelling. A name nobody has used needs "new person"; its shape is the reviewer's call ("Nadine L" is fine).

## The voice library

`profiles/<slug>/<machine>.json` in the data repo, one file per person **per machine**: a machine writes only its own files, so two machines enrolling one person never conflict, and `load_profiles` unions them. A profile is a **set** of voiceprints, never an averaged centroid: the same person over a conference codec and over a room mic are genuinely different recordings. Each voiceprint records the clip it came from, so a span enrols once.

**People** (`steno ui`) lists everyone, how many voiceprints each machine holds, and the [scorecard](#scorecard). `steno people-rename OLD NEW` renames a person everywhere: an alias in this machine's overlay, which every reader applies to every label, and this machine's profile file moves under the new name.

**The embedding model is 3D-Speaker ERes2Net**, chosen by a bake-off on this catalog's own recordings, not by VoxCeleb EER. The VoxCeleb ranking did not transfer: wespeaker ResNet293 has the best published EER (0.53%), yet at a mild threshold it could speak for 0–4% of segments here. ERes2Net tied TitaNet on accuracy (68.5% vs 70.8% on 365 segments), was better at threshold (52% covered at 88% correct), and is 26 MB against 101 MB. Margin over the runner-up mattered more than raw accuracy. 📎 [`wespeaker voxceleb/v2`](https://raw.githubusercontent.com/wenet-e2e/wespeaker/master/examples/voxceleb/v2/README.md) 🟢 `Ctrl+F ResNet293`

### Scorecard

How well the library knows each person (`steno scorecard`, and on People), graded against the names reviews gave. Every voiceprint is a line a person named. It is guessed the way `suggest` would (0.63, lead 0.15) from the library without its own recording, which is matched by file name so a moved recording is still one. Per person: lines, right, unnamed (no confident guess), named as someone else, and others named as them. Someone heard in only one recording is not graded: held out, the library has none of their voice, so only "others named as them" means anything for them. Like the probable-names measure, it grades single lines, not a group's mean voiceprint.

On 2026-10-18 (186 of Joseph's lines in 6 recordings): Joseph 86 right, 100 unnamed, and 2 other people's lines named as him. Ryan Jensen 0 of 70 and Darcy Bedford 0 of 31, each in 2 recordings: so far, one of their recordings does not recognise them in the other.

## On-screen hints

Most people are heard in one recording only, so the library has nothing to recognise them by. But a recorded call often shows who is talking: Meet, Zoom and Webex mark the speaking tile with a border or a sound icon, under that person's name. For each voice group the library could not name, the voice pass (`voices.screen_hints`) takes a frame at each of the group's review clips and asks a local vision model under Ollama which tile is marked. A name is kept as the group's `on_screen` when at least 2 frames agree and hold two thirds of the frames that named anyone. A name the screen gives two groups, or that the library already gave another group, is dropped: one person is one group, and the usual misread is the recorder's own lines, which the self-view never highlights, read as the person on screen. Review shows it as "On screen: probably Name" with the name typed in, not taken; the output marks it as a [probable name](#probable-names). It names no one.

It runs where config has a vision model, on any machine Ollama runs on:

```json
"vision": {"model": "qwen3.5:9b", "host": "http://localhost:11434"}
```

It yields to a game as DiariZen does (the `diarizen` `yield_to`); a game mid-pass leaves that recording without hints until `steno voices --regroup`.

Measured on 2026-10-18 against Joseph's reviews (frames at the middle of named lines; his own lines left out, since the library knows his voice): on 95 lines no rule or prompt was tuned on, `qwen3.5:9b` on the PC named 10 of 15 people right, none wrong, and held 5 back. 1 frame in 6 had no call on screen. Each frame takes about 4 s on the PC's GPU. Only Google Meet calls were tested. Plain OCR was tried first: it found most people's names on screen, but as many other known names besides (tabs, chat, people who never spoke), and it cannot see which tile is marked.

## Probable names

An unnamed line whose voice group has a `suggestion`, or failing that an `on_screen` hint, reads `[probably Name, unconfirmed] ` in txt, srt, vtt and tsv and in recall, and "probably Name?" in the transcript view (`formats.probable`). The marker is in the text itself, so a reader, person or model, needs no key to read it. It is rendered on read and never stored: review still asks about the voice, and only a person's answer becomes `[Name] `. A line a person decided, and a crosstalk line (`voice_alone`), never get one.

The guess is the group's stored suggestion, the same bar review uses (0.63, lead 0.15). Measured on 2026-10-18 by leaving each of the four reviewed recordings out of the library in turn and scoring its 742 named line voiceprints: 67 got a guess and 65 were right (97%). Both misses were someone in only one recording guessed as Joseph, who is in all of them. Higher scores were not more often right (one miss scored 0.77), so the marker states no percentage. A group's guess comes from its mean voiceprint, which this line-level test does not measure.

A suggestion is fixed when the recording is grouped, so a library that grew since does not update older guesses until `steno voices --regroup`.

## What was tried and dropped

Kept in git history (`git log -- members/steno/docs/SPEAKERS.md`, before 2026-10-17), not here, so nobody mistakes it for the plan:

- **Reading names off the video**: the meeting app's active-speaker ring and the name beside it, OCR'd with tesseract. It worked on Webex, but read the wrong text on Meet, getting 0–31% right.
- **The mic rule**: "a silent far-end track means the local speaker". It is unsafe when other people are in the room with the mic.
- **Voiceprints writing `[Name?]` labels on their own**: held-out precision was 84.8%, because an unenrolled voice that resembles an enrolled one is labelled with confidence.
- **Unsupervised clustering alone**: one sherpa-onnx attempt on an audiobook was no better than chance. Another under-clustered five people into three.

Audio only, DiariZen to group and a person to name replaced all four on 2026-10-16 ([bake-off](../experiments/speakers/bakeoff_2026_10/README.md)).

**Not yet:**

- the quote guard (Timeline Studio `spk-quote-guard`);
- `"diarizen"` on the PC, and the sweep running it unattended (`speaker-diarization` is off on the Mac until review has been tried on a handful of recordings);
- the one-time sealed test on 06-04 and 07-02 (`spk-sealed-test-v2`).
