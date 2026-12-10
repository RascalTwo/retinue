# mediapause

Pauses media on **both** machines while any app is using the mic, and resumes when the mic is free again.

Start dictating in Handy (or join a call, or record) → media pauses here *and* on the other machine. Stop → both resume. That's the whole feature.

It does **not** integrate with Handy. It polls the OS's own record of which apps are using the mic, every 200ms: CoreAudio's per-process `IsRunningInput` on the Mac, the `CapabilityAccessManager` mic-usage registry on Windows (the same record behind the taskbar's "using your microphone" icon). Neither needs a permission.

It used to watch the dictation hotkey and flip on each press. That drifted: anything that changed Handy's state without the key (clicking the overlay to cancel, a dropped press) left the toggle inverted until you pressed twice. Following the mic can't drift, because every poll starts from the real state.

## Layout

| Path | What |
|---|---|
| `mac/mediapause.swift` | Mac daemon source |
| `mac/MediaPause.app` | built bundle (what launchd runs) |
| `mac/com.mediapause.daemon.plist` | LaunchAgent template — `__ROOT__` substituted at install |
| `mac/install.sh` | substitutes and loads it; the upgrade path, safe to re-run |
| `shim/mrctl.m` + `.dylib` | MediaRemote shim (see below) |
| `windows/mediapause.ps1` | Windows daemon |
| `windows/native.cs` | TCP listener + sender, compiled at startup |
| `windows/mediapause.vbs` | autostart, copied to the Startup folder |
| `config.json` (Mac) / `windows/config.json` | per-machine config |

## Installing it

```sh
# Mac - fill in the shared token, build, then substitute the repo path into the
# plist template and load the agent. Re-run install.sh after moving the member.
cp config.example.json config.json
swiftc -O mac/mediapause.swift -o mac/MediaPause.app/Contents/MacOS/mediapause
codesign -s - --force mac/MediaPause.app
./mac/install.sh
```

On Windows, copy `windows/config.example.json` to `windows/config.json` and fill in
the same token. Then put a **shortcut** to `windows/mediapause.vbs` in the Startup
folder (`shell:startup`) — a shortcut, not a copy. The script locates
`mediapause.ps1` relative to itself, so it has to stay beside it; a copy sitting
alone in Startup would look next to itself and find nothing:

```powershell
$s = (New-Object -ComObject WScript.Shell).CreateShortcut(
  "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\mediapause.lnk")
$s.TargetPath = "<member>\windows\mediapause.vbs"; $s.Save()
```

## Operating it

```sh
# Mac
./mac/install.sh                                     # (re)start
launchctl bootout gui/$UID/com.mediapause.daemon     # stop
tail -f mediapause.log                               # beside this README

# Windows, from the machine itself - the log sits beside mediapause.ps1
type mediapause.log
```
Windows starts from `mediapause.vbs` in the Startup folder at login. To restart it
without logging out, run that `.vbs` from Explorer — **not** over SSH, which lands in
session 0 where the media API refuses to work.

## Config

```json
"exclude": ["obs"],                  // apps whose mic use never pauses anything
"peers":   ["<peer Tailscale IP>"],  // the other machine
"token":   "<shared secret>",        // must match on both machines
"verbose": true                      // Windows: logs every network message
```

`exclude` is per machine and matches a case-insensitive **substring** of the name the OS reports. The names differ by OS: Windows reports the exe path with `#` for `\` (`C:#Program Files#obs-studio#bin#64bit#obs64.exe`), the Mac reports the bundle ID (`com.obsproject.obs-studio`) or the process name for a command-line tool (`ffmpeg`). `obs` covers both. The log line `mic in use by …` prints the exact name to copy. Browsers can only be excluded whole: the OS says "Firefox is using the mic", not which tab.

`token` exists because the listener binds all interfaces, so it is reachable on the
LAN and not only over Tailscale. It lives in `config.json`, which is gitignored —
copy `config.example.json` and fill it in. Do not paste the real value into docs.

## Things that will bite you

**1. Handy's `lazy_stream_close` must stay off.** With it on, Handy holds the mic for 30 seconds after you stop, and media stays paused that long. It is off on both machines today.

**2. A quick Mac restart can fail to bind.** `FATAL: could not bind port 8765` right after `install.sh` means old connections on the port haven't expired yet. launchd keeps relaunching it and it comes up within about 30 seconds; nothing to do.

**3. The macOS pause goes through `/usr/bin/perl`, and that is not a joke.** Since
macOS 15.4 the MediaRemote framework only accepts commands from binaries carrying
Apple's own platform signature — not an entitlement any app can request. `perl` is
signed `com.apple.perl` and has no library validation, so it will load `mrctl.dylib`
and the call inherits that identity. Without this, `MRMediaRemoteSendCommand` returns
`true` and does nothing at all.

Also inside `mrctl.m`: that command is **asynchronous**, so the shim must sleep after
each send. Removing the sleep makes every pause silently fail while still reporting
success.

## Known limits, all accepted deliberately

- **Mac has one "now playing" slot.** With several apps playing we send the command N
  times (N = processes producing audio, from CoreAudio) and the slot hands off. Coarser
  than Windows, which pauses each session by identity and resumes only those.
- **Any app on the mic pauses both machines.** A Discord call, in-game voice chat or a Meet tab pauses media for as long as it holds the mic. Unpause by hand, or add the app to `exclude`.
- **While another app already holds the mic, Handy can't pause anything new.** The mic was already in use, so nothing changes when Handy starts.
- **Overlapping recordings resume early.** If both machines are recording, whichever stops first resumes media on both, though the other is still recording.
- **Unreachable peer is ignored**, 300ms timeout, never delays the local pause. A
  sleeping machine is not playing audio anyway.
