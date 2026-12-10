// mediapause (macOS) - pauses media on this machine and its peers while the mic is in use.
//
// Trigger: CoreAudio's per-process "is this app recording" flag, polled. State
// follows the mic, never a count of key presses, so it cannot drift - and with no
// event tap there is no Accessibility grant to lose on a rebuild.
//
// Every apply goes over the wire, including to ourselves: a mic change sends a
// command to 127.0.0.1 exactly as it does to a peer. One transit path, so local
// and remote incur the same latency and the machines stay in step.
import Foundation
import CoreAudio

// MARK: - Config

struct Config: Codable {
    var port: UInt16 = 8765
    var token: String = "change-me"
    var selfAddress: String = "127.0.0.1"
    var peers: [String] = []
    var verbose: Bool = false
    var exclude: [String] = []   // substrings of bundle IDs (or process names) whose mic use is ignored
}

func log(_ s: String) {
    let ts = ISO8601DateFormatter().string(from: Date())
    print("[\(ts)] \(s)")
    fflush(stdout)
}

// MARK: - Who is playing / recording (CoreAudio, per-process)

func addr(_ sel: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal,
                               mElement: kAudioObjectPropertyElementMain)
}

func processObjects() -> [AudioObjectID] {
    var a = addr(kAudioHardwarePropertyProcessObjectList)
    var sz: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &sz) == noErr,
          sz > 0 else { return [] }
    var objs = [AudioObjectID](repeating: 0, count: Int(sz) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &sz, &objs) == noErr
    else { return [] }
    return objs
}

func isRunning(_ o: AudioObjectID, _ sel: AudioObjectPropertySelector) -> Bool {
    var a = addr(sel)
    var v: UInt32 = 0
    var sz = UInt32(MemoryLayout<UInt32>.size)
    return AudioObjectGetPropertyData(o, &a, 0, nil, &sz, &v) == noErr && v != 0
}

/// Number of processes currently producing audio output.
/// NOTE: this property LAGS after a state change - it is a reliable "what is
/// playing right now" reading, but never a post-action assertion.
func playingCount() -> Int {
    processObjects().filter { isRunning($0, kAudioProcessPropertyIsRunningOutput) }.count
}

func bundleID(_ o: AudioObjectID) -> String {
    var a = addr(kAudioProcessPropertyBundleID)
    var id: Unmanaged<CFString>?
    var sz = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    if AudioObjectGetPropertyData(o, &a, 0, nil, &sz, &id) == noErr,
       let s = id?.takeRetainedValue() as String?, !s.isEmpty { return s }
    var pa = addr(kAudioProcessPropertyPID)
    var pid: pid_t = 0
    var psz = UInt32(MemoryLayout<pid_t>.size)
    _ = AudioObjectGetPropertyData(o, &pa, 0, nil, &psz, &pid)
    // No bundle ID (a command-line tool): fall back to the process name so it can be excluded.
    var name = [CChar](repeating: 0, count: 256)
    return proc_name(pid, &name, 256) > 0 ? String(cString: name) : "pid \(pid)"
}

/// Processes recording right now, minus the configured exclusions.
/// Reading this needs no mic permission - it is device state, not capture.
func micUsers() -> [String] {
    processObjects().filter { isRunning($0, kAudioProcessPropertyIsRunningInput) }.map(bundleID)
        .filter { id in !config.exclude.contains { id.range(of: $0, options: .caseInsensitive) != nil } }
}

// MARK: - Apply (the dumb end: obeys, never decides)

/// Resolve the project root by walking up from this executable until config.json
/// appears. Works from the .app bundle and from a bare binary alike, so moving the
/// whole directory needs no rebuild.
func projectRoot() -> String {
    let exe = Bundle.main.executablePath ?? CommandLine.arguments[0]
    var dir = URL(fileURLWithPath: exe).resolvingSymlinksInPath().deletingLastPathComponent()
    for _ in 0..<8 {
        if FileManager.default.fileExists(atPath: dir.appendingPathComponent("config.json").path) {
            return dir.path
        }
        dir.deleteLastPathComponent()
    }
    return ("~/retinue/members/mediapause" as NSString).expandingTildeInPath
}

let root = projectRoot()
let shimPath = root + "/shim/mrctl.dylib"
var pausedCount = 0
let applyQueue = DispatchQueue(label: "mediapause.apply")

func runShim(_ cmd: String, _ count: Int) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/perl")
    p.arguments = ["-e", "use DynaLoader; DynaLoader::dl_load_file(\"\(shimPath)\", 0) or die \"load failed\";"]
    var env = ProcessInfo.processInfo.environment
    env["MR_CMD"] = cmd
    env["MR_COUNT"] = String(count)
    p.environment = env
    p.standardOutput = FileHandle.nullDevice
    p.standardError = FileHandle.nullDevice
    do { try p.run(); p.waitUntilExit() } catch { log("shim failed: \(error)") }
}

// Adds to pausedCount, never resets it: a second PAUSE (say, from the peer) finds
// nothing playing and must not forget what the first one paused.
// shortcut: the first RESUME from either machine resumes all of it, even while the
// other machine's mic is still in use; track per-sender holds if that ever bites.
func applyPause() {
    applyQueue.sync {
        let n = playingCount()
        guard n > 0 else { log("apply pause: nothing playing, no-op"); return }
        pausedCount += n
        runShim("pause", n)
        log("apply pause: \(n) source(s)")
    }
}

func applyResume() {
    applyQueue.sync {
        guard pausedCount > 0 else { log("apply resume: we paused nothing, no-op"); return }
        runShim("play", pausedCount)
        log("apply resume: \(pausedCount) source(s)")
        pausedCount = 0
    }
}

// MARK: - Transport

var config = Config()

func sendCommand(_ cmd: String, to host: String) {
    DispatchQueue.global().async {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return }
        defer { close(fd) }
        // Short timeouts: a sleeping or absent peer must never delay the local pause.
        var tv = timeval(tv_sec: 0, tv_usec: 300_000)
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        var sa = sockaddr_in()
        sa.sin_family = sa_family_t(AF_INET)
        sa.sin_port = config.port.bigEndian
        sa.sin_addr.s_addr = inet_addr(host)
        let ok = withUnsafePointer(to: &sa) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
            }
        }
        guard ok else { log("send \(cmd) -> \(host): unreachable (ignored)"); return }
        let line = "\(config.token) \(cmd)\n"
        _ = line.withCString { write(fd, $0, strlen($0)) }
    }
}

/// Broadcast to ourselves AND every peer, over the same transport.
func broadcast(_ cmd: String) {
    sendCommand(cmd, to: config.selfAddress)
    for p in config.peers { sendCommand(cmd, to: p) }
}

func listenOn(_ address: in_addr_t, reuse: Bool) -> Int32? {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { return nil }
    var yes: Int32 = 1
    if reuse { setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size)) }
    var sa = sockaddr_in()
    sa.sin_family = sa_family_t(AF_INET)
    sa.sin_port = config.port.bigEndian
    sa.sin_addr.s_addr = address
    let bound = withUnsafePointer(to: &sa) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
        }
    }
    guard bound, listen(fd, 8) == 0 else { close(fd); return nil }
    return fd
}

/// On macOS a later process can bind 127.0.0.1:port over our wildcard bind and
/// silently eat our loopback self-commands (map_studio.py did, 2026-09-24).
/// So: wildcard WITHOUT SO_REUSEADDR (fails if anyone already holds the port),
/// plus our own explicit loopback socket, which blocks a later hijack.
func startServer() -> Bool {
    guard let any = listenOn(INADDR_ANY, reuse: false) else { return false }
    guard let lo = listenOn(inet_addr("127.0.0.1"), reuse: true) else { close(any); return false }
    serve(any)
    serve(lo)
    return true
}

func serve(_ fd: Int32) {
    DispatchQueue.global().async {
        while true {
            let c = accept(fd, nil, nil)
            if c < 0 { continue }
            var buf = [UInt8](repeating: 0, count: 256)
            let n = read(c, &buf, 255)
            close(c)
            guard n > 0, let s = String(bytes: buf[0..<n], encoding: .utf8) else { continue }
            let parts = s.trimmingCharacters(in: .whitespacesAndNewlines).split(separator: " ")
            // The listener is reachable on the LAN, not just Tailscale, so a shared
            // token keeps a stray host from toggling your media.
            guard parts.count == 2, parts[0] == config.token else { log("rejected message"); continue }
            switch parts[1] {
            case "PAUSE":  applyPause()
            case "RESUME": applyResume()
            default:       log("unknown command: \(parts[1])")
            }
        }
    }
}

// MARK: - State machine (the smart end: only the machine whose mic is in use decides)

enum State { case idle, paused }
var state: State = .idle

func poll() {
    let users = micUsers()
    switch (state, users.isEmpty) {
    case (.idle, false):
        state = .paused
        log("mic in use by \(users.joined(separator: ", ")): IDLE -> PAUSED")
        broadcast("PAUSE")
    case (.paused, true):
        state = .idle
        log("mic released: PAUSED -> IDLE")
        broadcast("RESUME")
    default: break
    }
}

// MARK: - Startup

func loadConfig() {
    let path = root + "/config.json"
    guard let data = FileManager.default.contents(atPath: path) else {
        log("FATAL: no config at \(path)"); exit(1)
    }
    do { config = try JSONDecoder().decode(Config.self, from: data) }
    catch { log("FATAL: bad config: \(error)"); exit(1) }
}

loadConfig()
log("mediapause starting; port=\(config.port) peers=\(config.peers)")

// Loopback is load-bearing: every apply, including our own, goes over it.
// Fail loudly at startup rather than silently doing nothing later.
guard startServer() else {
    log("FATAL: could not bind port \(config.port) - is another copy running?")
    exit(1)
}
log("listening on \(config.port)")

let timer = DispatchSource.makeTimerSource(queue: DispatchQueue(label: "mediapause.state"))
timer.schedule(deadline: .now(), repeating: .milliseconds(200))
timer.setEventHandler(handler: poll)
timer.resume()
log("watching the mic; excluding \(config.exclude)")

dispatchMain()
