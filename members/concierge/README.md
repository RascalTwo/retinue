# concierge

The voice hub on the NAS: the public door that my watch and my phone use to reach switchboard on the PC, and the phone page that lets me talk to Claude the way the watch does. It stores nothing: conversations come from Claude Code's transcripts, what I said from switchboard's log, and photos and videos are kept on the PC.

## Using it

Open your concierge address (`https://concierge.example.com`) on the phone. The first time, paste the switchboard secret. The page checks it and keeps it in the browser's localStorage, and **Forget secret** at the bottom clears it.

- **Talk:** tap, speak, tap **Stop**. Check the transcript, then **Send** or **Discard**.
- **Fast:** hold **Talk** for half a second, or press **Fast**. It sends once you've been quiet for 5 seconds; **Send now** skips the wait.
- **Type:** the box under Talk works with nothing attached too. A message that isn't sent, spoken or typed, stays in the box.
- **Attach:** take a photo, record a video, or choose several from the gallery. Each starts uploading at once and can be removed, or tapped to see it full screen, until you send. The lock on one makes it **private**: the Operator or a new chat can read it but not keep it, and History shows when it was deleted. On a bad signal it carries on by itself while the page is open. They go with what you say or type, or alone, up to 1 GB and 50 files per message. With **Automatic** they go to the Operator.
- **To:** where it goes. **Automatic** uses switchboard's lanes, and **Operator** and **New chat** are what they say. Once an answer arrives, the next message replies to that session, as on the watch.
- **Sessions:** every open session on the PC and the Mac. A sleeping Mac's sessions are greyed out. Picking one shows its recent conversation, and the next message goes to it.
- **History:** everything you said or typed, marked sent or not sent.

- **Go live:** the green button at the top of the page opens Live full screen. It asks for the microphone and the camera, and says plainly when either is blocked: without the microphone Live stops with a Try again, and without the camera it carries on with voice only. Talk, or show things to the camera: the conversation scrolls by with the camera floating over it, and the lines beside the camera are narrower. Answers are spoken in Harper's voice from the PC, or in the phone's own if the PC's isn't ready. The bar at the bottom is icons, as in the proof of concept's screen: the microphone and the camera turn each off (amber with a slash when off; off for the camera stops the pictures at once), the keyboard opens a type box, and **⋯** holds **Start over** (it asks first; it clears the screen and the PC's memory of this conversation, and the PC keeps what was said in its file); **End** (the X) returns to this page. There is no status line and no hint: only what is wrong is said, in red above the bar. Tapping the camera preview or a picture opens it full screen. A request, such as "how many of these do I have left?", is a card: a question goes to the Operator at once (the card says **Asked the Operator…**, then holds its answer with ✓ Answered, and Harper says it; with the phone away the answer waits on the card and arrives as a notification), and a change counts down (**Sending in 3…**, with a ✕ to cancel; a new sentence starts the count again) and goes to the Operator the same way, ending **✓ Done** with the Operator's reply. A hard-to-undo change (deleting, messaging someone, buying, unlocking) says so and waits for **Send**. A sent card has no ✕ and says it can't be taken back; one the Operator never answered says it can't tell whether it was done; a stale or not-delivered one has **Send anyway** or **Try again**. A card shows when pictures went with it and whether they are private files or kept: **Keep pictures** in **⋯** (off by default, remembered on this phone) keeps them. If the connection drops it reconnects by itself and shows the conversation again, and **End** returns to this page. The screen is kept awake meanwhile. It is `#live` in the address.
- **When the PC is busy** (a game wants its graphics card) the PC's `status` says `busy`: the camera stream is stopped and its button disabled with the reason, a calm "PC busy: voice only" line shows, and cards made meanwhile say they were sent as said. When it is free the page tells the PC what the camera was.
- **Live connection test:** a hidden screen at `#live-test` (open the page's address with `#live-test` on the end; nothing links to it). It fetches a ticket, opens the live socket and shows whether it connected or why not (`The secret was refused`, `PC offline`, or a socket that didn't open), the round trip's median and worst over 20 pings, a 5 minute silent-socket test with a countdown (it keeps the screen on, so it measures the network and not the phone's sleep), and a tone that is sent to the PC, compared when it comes back and played. A ticket reply that isn't JSON means the door couldn't reach the PC.

The line at the top says which machine is down. "PC offline" means nothing can be sent. "Mac asleep" means only the Mac's sessions are out of reach, and the Operator on the PC still answers.

## How it fits together

```
phone page / watch app → the public address (Caddy on front) → concierge on the NAS: Caddy checks the secret → Hono → switchboard on the PC (Tailscale)
```

- `server/app.ts` forwards the watch app's routes (`/voice /audio /latest /sessions /chat`), `/history` and `/media` to switchboard unchanged, and answers `/status`. Caddy in front refuses any POST without the secret before the app sees it, and switchboard checks it again.
- The live socket doesn't go through Hono (and carries the whole Live screen, [switchboard's README](../switchboard/README.md#live) has the frames): `POST /live/ticket` and `GET /live/ws` go from this Caddy straight to `live.py` on the PC, and any other `/live/*` is refused there. The Caddyfile change is `../switchboard/live/Caddyfile.patch` (ADR); until it is applied in homelab and deployed, Live and the test screen say the secret or the socket failed.
- The page (`src/`) uses the watch app's own switchboard client and quiet detector (`../switchboard/watch-app/src/pkjs/client.js`, `endpoint.js`), so the two talk to switchboard identically. The microphone is recorded as 16 kHz 16-bit mono PCM, the same audio the watch sends.
- `src/LiveView.tsx` is the Live screen, `useLiveSession.ts` its socket, microphone, camera and voice, `liveState.ts` what the PC's messages make of the screen, and `speaker.ts` the order answers are spoken in. `live.css` is its own light and dark colours.
- `src/uploads.ts` sends a file in pieces of 4 MB, and switchboard says how much it has after each (ADR).
- The design and the alternatives are in the ADR.

## Working on it

`npm run check` runs format, lint, types, the server tests, the build and the browser journeys (Playwright on the built page, with switchboard and the live socket faked, and Chromium's fake microphone). `npm run dev` serves the page with Vite, which needs a real switchboard behind it.

## Deploy

From Git Bash on the PC, which has the NAS key and `~/.config/concierge/env` (`CONCIERGE_NAS` and `HOMELAB`, as `deploy.env.example` shows): `bash ~/retinue/members/concierge/deploy.sh`. It builds the page and the server (one bundled file, so the NAS needs no `node_modules`) and copies them with the Caddyfile to `/mnt/tank/apps/concierge/`. It copies the secret from voice-relay's env on the NAS, then deploys homelab's `nas-apps/concierge/compose.yaml` and restarts the containers. The public name is a block in homelab's `lightsail/Caddyfile` pointing at `my-nas:8091`.
