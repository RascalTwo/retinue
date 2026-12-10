# mediapause (Windows) - pauses media here and on peers while dictating.
#
# Runs in the user's interactive session (session 1). That matters: the Windows
# media API refuses to work from session 0, which is where SSH lands you. The
# Startup-folder .vbs gives us session 1 for free.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$cfg  = Get-Content (Join-Path $root 'config.json') -Raw | ConvertFrom-Json
$logPath = Join-Path $root 'mediapause.log'

function Log($m) {
    $line = "[{0}] {1}" -f (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'), $m
    Add-Content -Path $logPath -Value $line -Encoding UTF8
}

Add-Type -Path (Join-Path $root 'native.cs')

# ---- media (WinRT SMTC) ------------------------------------------------------
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $t) { $x = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $x.Wait(-1) | Out-Null; $x.Result }
[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime] | Out-Null

$script:pausedIds = @()

function Get-Mgr {
    Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) `
          ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
}

function Apply-Pause {
    # Adds to pausedIds, never resets it: a second PAUSE (say, from the peer) finds
    # nothing playing and must not forget what the first one paused.
    # shortcut: the first RESUME from either machine resumes all of it, even while the
    # other machine's mic is still in use; track per-sender holds if that ever bites.
    $before = $script:pausedIds.Count
    try {
        $mgr = Get-Mgr
        # Pause EVERY playing session, not just the current one - GetCurrentSession
        # would leave a second playing app running.
        foreach ($s in $mgr.GetSessions()) {
            if ($s.GetPlaybackInfo().PlaybackStatus -eq 'Playing') {
                if ((Await ($s.TryPauseAsync()) ([bool])) -and $script:pausedIds -notcontains $s.SourceAppUserModelId) {
                    $script:pausedIds += $s.SourceAppUserModelId }
            }
        }
        if ($script:pausedIds.Count -eq $before) { Log "apply pause: nothing playing, no-op" }
        else { Log ("apply pause: " + ($script:pausedIds -join ', ')) }
    } catch { Log "apply pause FAILED: $($_.Exception.Message)" }
}

function Apply-Resume {
    if ($script:pausedIds.Count -eq 0) { Log "apply resume: we paused nothing, no-op"; return }
    try {
        $mgr = Get-Mgr
        # Resume ONLY what we paused; anything you had paused yourself stays paused.
        foreach ($s in $mgr.GetSessions()) {
            if ($script:pausedIds -contains $s.SourceAppUserModelId) { Await ($s.TryPlayAsync()) ([bool]) | Out-Null }
        }
        Log ("apply resume: " + ($script:pausedIds -join ', '))
    } catch { Log "apply resume FAILED: $($_.Exception.Message)" }
    $script:pausedIds = @()
}

# ---- mic state -------------------------------------------------------------
# Windows' own "app is using your mic" record: LastUsedTimeStop is 0 while an app
# holds the mic. Desktop apps sit under NonPackaged, Store apps directly under the key.
$micKey = 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone'
function Get-MicUsers {
    Get-ChildItem $micKey, "$micKey\NonPackaged" |
        Where-Object { $_.GetValue('LastUsedTimeStop') -eq 0 -and $_.GetValue('LastUsedTimeStart') -gt 0 } |
        ForEach-Object { $_.PSChildName } |
        Where-Object { $n = $_; -not ($cfg.exclude | Where-Object { $n.IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -ge 0 }) }
}

[MP]::Token = $cfg.token
[MP]::Port  = [int]$cfg.port
Log "mediapause starting; port=$($cfg.port) peers=$($cfg.peers -join ',')"
[MP]::StartServer()

function Broadcast($cmd) {
    # Loopback included deliberately: our own apply takes the identical path as a
    # peer's, so both machines see the same latency and stay in step.
    [MP]::Send($cfg.selfAddress, $cmd)
    foreach ($p in $cfg.peers) { [MP]::Send($p, $cmd) }
}

# ---- state machine ----------------------------------------------------------
# State follows the mic, never a count of key presses, so it cannot drift.
$state = 'idle'

while ($true) {
  # ErrorActionPreference=Stop turns any transient hiccup into a silent death with
  # nothing to restart us (2026-10-18: died with no log line), so log and carry on.
  try {
    $evt = $null
    if ([MP]::Events.TryTake([ref]$evt, 200)) {
        if ($cfg.verbose) { Log "raw event: $evt" }
        switch -Regex ($evt) {
            '^READY'      { Log $evt }
            '^ERROR'      { Log "FATAL: $evt"; exit 1 }
            '^REJECTED'   { Log "rejected message" }
            '^CMD PAUSE'  { Apply-Pause }
            '^CMD RESUME' { Apply-Resume }
        }
    }

    $users = @(Get-MicUsers)
    if ($users.Count -and $state -eq 'idle') {
        $state = 'paused'; Log ("mic in use by " + ($users -join ', ') + ": IDLE -> PAUSED"); Broadcast 'PAUSE'
    } elseif (-not $users.Count -and $state -eq 'paused') {
        $state = 'idle'; Log "mic released: PAUSED -> IDLE"; Broadcast 'RESUME'
    }
  } catch {
    try { Log "loop error (continuing): $($_.Exception.Message)" } catch {}
    Start-Sleep -Milliseconds 200
  }
}
