# One shot, no retries. Runs VibeVoice on the 3 tuning meetings in 20-min chunks; aborts the moment a game starts.
$ErrorActionPreference = "Continue"
$B = $env:BAKEOFF_DIR; if (-not $B) { throw "set BAKEOFF_DIR to the folder holding the bakeoff venvs and audio" }
Set-Location $B
function GameRunning { [bool](Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ($_.Path -like "*steamapps*" -or $_.Path -like "*Epic Games*") }) }
"START $(Get-Date -Format o)" | Out-File "$B\vv_guard.log"
if (GameRunning) { "ABORT game already running" | Out-File -Append "$B\vv_guard.log"; exit 1 }
$p = Start-Process -FilePath "$B\vvvenv\Scripts\python.exe" -ArgumentList "run_vibevoice.py $B $B\vv_out 20 2026-07-23 2026-07-30 2026-05-28" -RedirectStandardOutput "$B\vv_run20.log" -RedirectStandardError "$B\vv_run20.err" -PassThru -NoNewWindow
while (-not $p.HasExited) {
  if (GameRunning) {
    Get-CimInstance Win32_Process | Where-Object { $_.ParentProcessId -eq $p.Id } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Stop-Process -Id $p.Id -Force
    "ABORT game started $(Get-Date -Format o)" | Out-File -Append "$B\vv_guard.log"
    exit 2
  }
  Start-Sleep -Seconds 5
}
"EXIT $($p.ExitCode) $(Get-Date -Format o)" | Out-File -Append "$B\vv_guard.log"
