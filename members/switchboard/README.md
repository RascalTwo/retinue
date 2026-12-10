# switchboard

Carries what I dictate on my Pebble, or on my phone through [concierge](../concierge/), to Claude Code sessions, and their answers back to my wrist. It runs on the PC, and reaches the Mac's sessions over ssh by running this same file there. The Mac runs no service of its own, and the ADR has why it's split this way.

## Using it

1. Open the watch app (`watch-app/`) and talk. Check the text, then send.
2. The watch confirms where it went: `New chat`, a session's name, or `Sent to Operator`.
3. The answer arrives as a notification, split into parts if long.
4. The app stays open after sending and shows the answer itself; while it waits, the notification is held back. If you leave, notifications resume, and opening the app shows what you haven't read. Select replies to that session by voice, hold Select starts something new. Replying to the notification itself also works, but it uses the Pebble app's dictation, which fails with the phone locked.

Each message takes the first lane that fits:

| Lane | Example | Goes to |
|---|---|---|
| Replied to a notification | | The session that sent it. If its tab is closed, the Operator |
| You named it | `New chat, ...`, `Tell usher ...` | A new tab, or the one session matching that word |
| d1 is at least 90% sure | `Look up ...` | A new tab, or the session d1 picked |
| Anything else | `Ship it` | The Operator, which answers, passes it on, or asks you |

New chats open as tabs in herdr's `voice` workspace, in full bypass mode, and stay open until I close them. The Operator is the exception: after 55 minutes untouched it closes itself, and the next message starts a fresh one that wakes the shared memory with the current skills, MCP servers and instructions. `auto-handoff` keeps big sessions healthy as usual. A message goes to any session, including the one on my screen; if its box has unsent text, the two join and send together. If the machine running switchboard is down, the watch says `Mac offline, not sent` (or `PC offline, not sent` through concierge). From the PC, a message for a Mac session while the Mac sleeps gets `Mac asleep, not sent`. Either way nothing is kept to run later.

Press Down for the list, or hold Select on the transcript and answer screens, where Down scrolls: Automatic (the lanes above), Operator, New chat, Settings, then every open session with its status, context size and prompt-cache time. Pick a session to read its recent conversation, newest first, then press Select to talk to it. Pick one before talking, or after reading the transcript to send it there.

**Fast mode:** set the app as both quick launches, hold Up for the usual flow and hold Down for fast mode. To change which way of opening it is fast, pick Settings in the list: each quick-launch button and the app menu toggles between Fast and Ask, saved on the watch for the next launch. Out of the box only Down is fast. Fast mode buzzes once and listens; when you've been quiet for 5 seconds it buzzes twice, transcribes and sends without asking, buzzes long when it's sent and shows what it heard, then the answer as usual. After a second of quiet the screen counts down to sending; talking again cancels it, and Select sends right away. It ignores any unread answer, since that came as a notification. Nothing said in 10 seconds gives up.

On the watch, the buzzes mean: one short, listening; two short, transcript ready to send; one long, sent; long then short, answer arrived; three quick, something failed. So after one short buzz talk, press Select, wait for two short, and press Select to send.

## Memory

Every voice tab, the Operator included, is one assistant with one memory, so closing a tab or compacting loses nothing. `memory-prompt.md` goes in front of each tab's own prompt and has it run [OptMem](https://github.com/VictorTaelin/OptMem): `~/.optmem/memo wake` first, then a one-line `memo note` for anything worth keeping. The log and its summary tree are in `~/.agents/state/switchboard/assistant-memory` (`~/.optmem/memory` links there). Knowledge another agent would need also goes to basic-memory as a full note. The ADR has why both.

To see what it remembers: `~/.optmem/memo wake`, or `~/.optmem/memo recall <regex>`. OptMem doesn't update itself: to update, download `memo` again into `~/.optmem/`. Never edit the memory files by hand.

## How it fits together

```
Watch app audio → /audio → transcribed (by Live's ear, else here) → shown on the watch → you approve → /voice
Watch app or phone page → concierge's public address (front) → concierge (NAS, checks the secret) → this service (Tailscale only) → herdr
Answers: session goes idle → last message → Home Assistant notification → Pebble
Replies: Pebble → Home Assistant event, tagged with the herdr pane → this service
```

The door is [concierge](../concierge/), deployed from `nas-apps/concierge` in the homelab repo. Replies to a notification need the phone to reach Home Assistant, which isn't public, so they may fail away from home; open the watch app and reply from there instead.

## Photos and videos

The phone page uploads files to `/media` in pieces, and they're kept forever in `<SWITCHBOARD_MEDIA>\<day>\` (ADR). What hasn't been sent waits in the private folder, for a day. The session that gets the message is told the paths, and `media-prompt.md` tells every voice tab to look through the read-image-locally and read-video-locally skills, because a picture a session opens itself stays in its transcript.

**Private files** are locked on the page before sending (ADR). They stay in the private folder (`private-folder`, below), where every upload also waits, and are deleted when the session says it's done (`switchboard.py done <path>`), 2 hours after that session last did anything, or a day after sending. They only go to tabs switchboard opened, which are started with a setting that stops them opening that folder, as is the caretaker. To move the folder, write its path in `~\.config\switchboard\private-folder`, restart switchboard, and close the open voice tabs and the caretaker's. Keep it outside the uploads folder (copied to the NAS) and your user folder (backed up). At start switchboard adds the folder to ttyimgspool's ignore file (`~\.config\ttyimgspool\ignore`, when that hook is installed) so its picture-copying hook never copies a private picture; it never removes a line.

## Live

`live/` is a second process, apart from `switchboard.py` so that a crash in one can't stop the other: the PC's side of the phone's Live screen. The phone talks and shows things to its camera; this hears, looks, answers and lists requests, and everything stays on the PC except what a question needs. A request classed as a question goes to the Operator as words, worded as a question with a line telling it to change nothing, through this process's own door (`/voice` with `to: operator` and `live: <card id>`); when the Operator answers, `switchboard.py` POSTs the answer to `live.py`'s `/live/answer`, which puts it on the card and has Harper say it, and only when no phone had it does the Home Assistant notification go out (ADR). Questions listed together go as one numbered message, each answer landing on its own card; a question from a sentence more than ten minutes old is listed but not sent by itself (Send anyway). Opening the Operator is one message at a time, so several at once never open several tabs (ADR). A change goes the same way after 4 quiet seconds with nothing being said or listed, or 1.5 seconds after the phone closes Live: the card counts down ("Sending in 3"), goes to the Operator as one plain sentence with its exact values under a note that it is a request to carry out (the Operator may use the caretaker; reply in one sentence), and shows the Operator's reply when it comes. A correction changes the waiting card, "never mind" removes it, and once it is with the Operator it can't be taken back (the card and Live say so). A change that is hard to undo (deleting or removing, telling or sending to a person, buying or ordering, unlocking, disarming; judged by the list-maker and a word list in `intents.py`, either enough) waits for a **Send** tap and is never sent by a timer or by closing the phone; so does one more than 10 minutes old (Send anyway), including any left unsent by the step before. A change the Operator took and never answered says it can't tell whether it was done, and isn't offered again. A request's pictures go along only when the words and exact codes can't do it (no barcode, and it can only be called "this"): up to three, uploaded from memory to this process's `/media` as **private** files, so the deleting rules above apply; the **Keep pictures** switch in the phone's ⋯ menu sends them as kept uploads instead, and the card says how many went and which (ADR). Live still writes no picture to disk. Both processes must be restarted for this.

The socket: the phone POSTs `/live/ticket` with the secret and gets a one-use code that lives 30 seconds, then opens `/live/ws?t=<code>` (ADR). Every binary frame starts with a type byte: 0 echo (the connection test), 1 audio and 2 a picture (phone to PC), 3 an answer's WAV and 4 a whole picture (PC to phone). Everything else is JSON. A ping answers with a pong, as it did before.

| File | What it is |
|---|---|
| `live.py` | The server: ticket, socket, one session at a time (a new one closes the old with code 4001), a ping every 20 seconds, messages up to 2 MB. Also `POST /live/transcribe` for switchboard's dictation (below). Starts the ear and Harper in the background, so the socket is open at once and the phone is told when each is ready |
| `conversation.py` | The conversation: what was said and shown, the router, the answers, the request list, the cancel rules, and what a returning phone is shown. Also: a request goes to the Operator as soon as it is listed (hard-to-undo ones wait for a tap) and is acknowledged aloud with a spoken "Got it."; a change that is ready while an earlier message is unanswered is held and goes with the others when the answers land (questions never wait) (ADR, ADR); a phone connecting asks switchboard to have an Operator tab open (`/operator/wake`, ADR). Frozen behaviour from the proof of concept |
| `ear.py`, `ear_worker.py` | The sentence cutter (loud starts one, 1.5 s of quiet ends it, partial words meanwhile), and the transcriber it talks to. The worker runs in transcribe-media's Bark venv (`~\.cache\transcribe-media\bark`), kept loaded, about 2.2 GB of graphics memory. One request at a time, behind a lock that dictation shares. `cut` splits a recording over 2 minutes at the quietest 100 ms before 110 s; `hear_all` hears the pieces and joins the words. A failure is an `EarError` (`EarBusy` when it waited too long), never empty text |
| `eyes.py` | The pictures, in memory only: three that differ per sentence, eight for "look closer", and the barcode rules |
| `understand.py`, `intents.py` | The router (what kind of sentence, and what was in view) and the list-maker. Their prompts are the proof of concept's, unchanged; `intents.py` adds a rule that a request phrased as asking someone, or finding out, is a question The list-maker is shown only what can still change (unsent cards' sentences, the newest 16 lines, the last 12 sent requests as context), tried twice, and a failure is said aloud (ADR). `scores/long_talk.py` times it over a 60-request talk |
| `ask_operator.py` | Hands a question's words to switchboard's door. Not named `operator.py`, which would shadow Python's own |
| `gemma.py` | The one place that names the model, its `num_ctx` and its `keep_alive`. Every caller uses it, because a different `num_ctx` makes Ollama reload the model (4 to 9 s). It is warmed when a phone connects |
| `voice.py` | Harper (`gradium/phonon-31m-en`, ptts 0.7.1) on the processor, loaded from `~\.cache\live\hf` (downloaded there on first start if missing). When it isn't ready or fails the phone's own voice speaks that answer (ADR) |
| `store.py` | The file the conversation is kept in |

**The conversation is kept in `~\.agents\state\switchboard\live\conversation.jsonl`**: words, answers and the request list, appended as they happen and replayed after a restart. Audio and pictures are never written to disk; pictures live in memory until the process stops. **Start over** (on the phone) appends a marker and empties the screen and the PC's memory; what was said before stays in the file, and deleting the file is how to forget it (ADR).

Settings, as environment variables or lines of `~\.config\switchboard\env` (see Setup): `LIVE_HOST` and `LIVE_SWITCHBOARD` (required: the PC's Tailscale address, and switchboard's, `http://<it>:8791`), `LIVE_PORT`, `LIVE_ORIGINS` (comma-separated, e.g. `https://concierge.example.com`, to refuse any other site's page; empty allows any), `LIVE_OLLAMA` (Ollama's address, default `http://127.0.0.1:11434`), `LIVE_STATE` (the folder for the conversation and the ear's log), `LIVE_EAR_PYTHON` (the transcriber's Python) and `LIVE_VOICE_HF` (where Harper's weights are). It reads the same `~\.config\switchboard\secret`, and logs to `~\.agents\state\switchboard\live.log`, never the URL, which carries the ticket.

It is a uv script with every dependency pinned and locked (`live/live.py.lock`); the first start downloads them. Setting it up on the PC is in the deploy runbook the build wrote, and in short:
- `git pull` in `~\retinue`, so `live\` is there.
- Let the NAS reach it: a Tailscale ACL rule from the NAS to the PC on tcp:8792, and an inbound Windows firewall rule for port 8792 from the NAS's Tailscale address only, e.g. `netsh advfirewall firewall add rule name="live" dir=in action=allow protocol=TCP localport=8792 remoteip=<the NAS's Tailscale address>` from an elevated prompt. The NAS side is the patch `live/Caddyfile.patch` to homelab's `nas-apps/concierge/Caddyfile`, which takes the PC's address from `LIVE_UPSTREAM=<the PC's Tailscale address>:8792` in `/mnt/tank/apps/concierge/env` beside `VOICE_SECRET`.
- Register the task, as switchboard's is (at logon, not elevated): `schtasks /Create /TN live /SC ONLOGON /RL LIMITED /TR "C:\Python312\pythonw.exe <home>\retinue\members\switchboard\live\live.pyw"`, then `schtasks /Run /TN live`. `live.pyw` keeps `uv run --script live.py` running with no console window and restarts it if it exits.
- Check from the PC: `curl -i -X POST http://<PC's Tailscale address>:8792/live/ticket` answers `401 Refused`.
- Remove it with `schtasks /Delete /TN live /F` and ending the `pythonw` and `uv` processes it started.

**Dictation uses Live's ear** (ADR). switchboard's `transcribe()` POSTs the recording's 16 kHz 16-bit mono PCM to `live.py`'s `/live/transcribe` (the same address and secret as `/live/answer`, tailnet only) and gets `{"text", "ms", "pieces"}`: a few tenths of a second instead of 7 to 10 (the old way loads the transcriber afresh for each recording). The ear answers 503 `{"busy": true}` if another sentence kept it for 10 s, 500 `{"error"}` if it failed on this audio, 400 for no audio or a half sample, 413 over 20 MB. On any of those, on Live being down or answering after 30 s, switchboard logs `live ear: <why>; transcribing here` in `log.jsonl` and runs the per-recording transcriber it always did, so dictation never depends on Live. On the Mac there is no Live and nothing changes. Search `log.jsonl` for `live ear` to see how often it fell back.

**Graphics memory:** Gemma (via Ollama) and the one ear (shared with dictation, so no second transcriber is loaded per recording) take about 11 GB. Only one ear and one Gemma setting fit beside the desktop, d1 and steno, so the proof of concept (`live-poc`, on 127.0.0.1:8447) should be stopped before this one is started.

**Busy mode** (ADR): when something else wants the graphics card, Live gives it back and shrinks to voice. `busy.py` takes a reading every 5 s: the file `busy` in Live's state folder (`~\.agents\state\switchboard\live`), a program named in `busy-programs.txt` there (one per line, optional, for a game the rest misses), one program using the 3D engine 30 percent or more, or a full-screen program in front using it 10 percent or more. Busy after 2 readings in a row (about 8 s), free after 6 (about 33 s). Busy: the phone is told in `status` (`busy: true`) and turns the camera off, Gemma is unloaded (8.8 GB back at once), the ear stays, and `qwen3.5:4b` on the processor (`gemma.Small`, `num_gpu` 0) sorts and chats. Each request sentence becomes one card **in the words said** (no list-maker): a question (`intents.asks_by_words`) goes to the Operator at once, a change after 4 quiet seconds, a hard-to-undo one on a tap. Free again: Gemma is warmed back if a phone is connected and Live says so once. To simulate a game: create the `busy` file, delete it to end. The log says `the PC is busy: <why>`.

**Waking the Operator** (ADR): when a phone connects to Live, `live.py` POSTs `/operator/wake` (same secret). switchboard answers at once and, in a thread, opens an Operator tab under the same `operator_lock` as `to_operator` if none is open or opening, sending it nothing, so the first request doesn't wait about 100 s for the tab to start. Nothing happens if one is there. A woken tab nobody uses closes after the usual 55 idle minutes, counted from when it opened.

**Tests**, none needing the network or the PC: `live/check.sh` (the busy journey, its debounce and rules included) runs `test_live.py` (the ticket, the socket, one session, limits, `/live/transcribe`), `test_parts.py` (the ear's protocol against a fake worker, cutting long recordings, the barcode rule, picking pictures, cutting speech into sentences, Harper's fallbacks, the file, which changes are hard to undo, the Operator's door with a fake `/media`) and `test_conversation.py` (journeys through the real socket with a fake ear, Gemma, Harper and Operator, answers posted to `/live/answer` as switchboard does). `live/test_door.py` runs the real NAS Caddyfile plus the patch on a local Caddy: `CADDY_BIN=<caddy 2.10> NAS_CADDYFILE=<homelab>/nas-apps/concierge/Caddyfile live/test_door.py`. How well the real Gemma does is scored apart, over a tunnel to the PC's Ollama (`LIVE_OLLAMA=http://127.0.0.1:11510`): `live/scores/intents.py` (the list-maker; the proof of concept scored 12/14; the last lines score which changes wait for a tap and when a picture is called for), `live/scores/route.py` (the router, with and without the request just before; the proof of concept scored 41/45); `LIVE_CODE=<folder>` scores another copy of `live/` and `live/scores/once.py` (no sentence with two answers, and looking closer reads a date seen in the middle of a sentence).

## Is it working?

`~/.agents/state/switchboard/log.jsonl` has every message, its lane and any error. Each `d1` line has d1's pick, confidence and top three, including for messages you routed by hand (`lane: picked`), so those are labelled data for tuning the cutoff. `run.log` beside it has crashes.

## The Mac's sessions, from the PC

On the PC, the Mac's sessions show with panes like `mac:w1Y:pQ`, and the watch list labels them `Mac · …`. switchboard gets them by running `switchboard.py remote sessions|chat|prompt` on the Mac over ssh (host `workmac` in `~/.ssh/config`). Any message travels on stdin, and pane ids are checked before they reach the Mac's shell. It uses paramiko, because Windows' own ssh client hung on most calls made from Python. When the Mac doesn't answer, its sessions stay listed from the last time it did, greyed out and marked `Mac asleep`.

For the Operator, `switchboard.py list` prints every session on both machines and `switchboard.py read <pane>` prints one.

**Labels for pantry:** `POST /label` (`label.py`) takes a photo of a product's label, with its barcode in `X-Barcode`, and answers `{name, brand, size, piecesPerPack, kind}`. Each photo is one stripped `claude -p` on Haiku (its own system prompt, no MCP servers, settings, skills or saved session: about 4.5k tokens and 5 to 10 s), run in a folder holding only the photo, which is deleted after. A Hy-Vee or Aldi own-brand barcode also gets web search on that store's site. It has its own secret (below), which opens nothing else (ADR).

## Setup (PC)

- `~\.config\switchboard\secret` (the secret, mode 600) and `ha-token` (a Home Assistant long-lived token).
- `~\.config\switchboard\env`, `KEY=value` per line (`env.example` lists them; an environment variable of the same name wins). `config.py` reads it, and a missing required one stops the start naming the key and this file: `SWITCHBOARD_HOST` (this machine's Tailscale address) and `SWITCHBOARD_HA` (Home Assistant, `host:port`); on the PC also `SWITCHBOARD_LIVE`, `SWITCHBOARD_MEDIA` (where uploads are kept; the NAS copies it), `LIVE_HOST` and `LIVE_SWITCHBOARD` for Live. `private-folder`, beside it, names the private folder.
- `~\.config\switchboard\label-secret`: pantry's secret for `/label` only, the same value as `LABEL_SECRET` in `/mnt/tank/apps/pantry/app.env` on the NAS. Without the file, `/label` refuses everyone. It uses the PC's own Claude Code login.
- Scheduled task `switchboard`, at logon and not elevated, runs `pythonw daemon\switchboard.pyw`. That keeps `uv run --script switchboard.py` running with no console window, restarts it if it exits, and logs to `~\.agents\state\switchboard\run.log`. It needs herdr's server (the caretaker's `herdr-server` task).
- Transcription goes to Live's ear first; the fallback is the steno way: `parakeet-venv`'s Python running `~\transcribe-media\transcribe.py`, with whisper.cpp's paths set in `switchboard.py`.
- d1 is `d1:3b-q8_0` in Ollama 0.40.16 or later. `d1:2b` ships only for MLX, and at the 0.9 cutoff the 3b model made no wrong direct routes on the 40 probe sentences.
- The Operator's OptMem diary is `~\.agents\state\switchboard\assistant-memory`, and voice tabs get `MEMORY_DIR` pointed at it. It is the only copy: the Mac's old one stopped at the 2026-11-16 switch-over.
- Notifications are tagged `sbp`, and the Mac's `sb`, so each machine answers only replies to its own.

## Setup (Mac)

The Mac runs nothing for voice: the PC runs `switchboard.py remote …` from this checkout over ssh, which needs herdr and Claude Code's transcripts, not the secret or a token. Its launchd job (`com.r2.switchboard`) was retired on 2026-11-16; `daemon/com.r2.switchboard.plist` is kept only for running it on the Mac again.

- The secret lives in three places: the PC's `~\.config\switchboard\secret` (the source copy), `VOICE_SECRET` in `/mnt/tank/apps/concierge/env` on the NAS, and `watch-app/src/pkjs/secret.js` here (gitignored). To rotate, change all three, rebuild the watch app, and paste the new one on the phone page.
- The Mac keeps `~/.config/switchboard/env` too: `CONCIERGE_URL` for the watch app's build, and `SWITCHBOARD_HOST` and `SWITCHBOARD_HA` to run the service or `tell` here. `remote` needs none.
- To run the service on the Mac again: copy the PC's `secret` and `ha-token` into `~/.config/switchboard/` (mode 600), render `daemon/com.r2.switchboard.plist` into `~/Library/LaunchAgents` as usher's README describes, then `launchctl bootstrap gui/$(id -u) <plist>`. Don't `pkill` it by path: the Operator's command line contains this path too.
- Watch app: `./build.sh` in `watch-app/` (it reads `CONCIERGE_URL` from `~/.config/switchboard/env`, writes the gitignored `src/pkjs/config.js` and `package.json`, and runs `pebble build`), then install through the home PC, which is paired with the phone for wireless debugging (the Mac can't reach the home LAN): turn on Wireless debugging on the phone, `scp watch-app/build/watch-app.pbw my-pc:switchboard.pbw`, then `ssh my-pc 'adb connect <ip:port> && pebble install --adb <ip:port> switchboard.pbw'`. The first try can fail with "Connection to remote host was lost"; run it again.

Test the rules with `./test_switchboard.py` (no network), and fast mode's quiet detection with `node watch-app/test_endpoint.js`. The d1 probes behind the 90% cutoff are in `~/.agents/state/pebble-voice/`.
