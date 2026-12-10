# One shot, no retries: DiariZen on one tuning meeting under a VRAM cap; killed the moment a game starts.
$B = $env:BAKEOFF_DIR; if (-not $B) { throw "set BAKEOFF_DIR to the folder holding the bakeoff venvs and audio" }
Set-Location $B
$env:DZ_VRAM_FRAC = "0.4"
function GameRunning { [bool](Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ($_.Path -like "*steamapps*" -or $_.Path -like "*Epic Games*") }) }
"START $(Get-Date -Format o)" | Out-File "$B\dz_guard.log"
if (GameRunning) { "ABORT game already running" | Out-File -Append "$B\dz_guard.log"; exit 1 }
$p = Start-Process -FilePath "$B\dzvenv\Scripts\python.exe" -ArgumentList "run_dz.py $B\2026-05-28.wav $B\dz_out\2026-05-28__guarded.json cuda 8" -RedirectStandardOutput "$B\dz_guarded.out" -RedirectStandardError "$B\dz_guarded.err" -PassThru -NoNewWindow
while (-not $p.HasExited) {
  if (GameRunning) { Stop-Process -Id $p.Id -Force; "ABORT game started $(Get-Date -Format o)" | Out-File -Append "$B\dz_guard.log"; exit 2 }
  Start-Sleep -Seconds 5
}
"EXIT $($p.ExitCode) $(Get-Date -Format o)" | Out-File -Append "$B\dz_guard.log"
