# Watchdog self-test: a harmless python sleep stands in for DiariZen; a copy of ping.exe under a "steamapps" folder stands in for a game.
$B = $env:BAKEOFF_DIR; if (-not $B) { throw "set BAKEOFF_DIR to the folder holding the bakeoff venvs and audio" }
function GameRunning { [bool](Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ($_.Path -like "*steamapps*" -or $_.Path -like "*Epic Games*") }) }
"START $(Get-Date -Format o)" | Out-File "$B\wd_test.log"
$p = Start-Process -FilePath "$B\dzvenv\Scripts\python.exe" -ArgumentList "-c `"import time; time.sleep(300)`"" -PassThru -NoNewWindow
New-Item -ItemType Directory -Force "$B\wdtest\steamapps" | Out-Null
Copy-Item C:\Windows\System32\PING.EXE "$B\wdtest\steamapps\fakegame.exe" -Force
Start-Sleep -Seconds 6
$g = Start-Process -FilePath "$B\wdtest\steamapps\fakegame.exe" -ArgumentList "-n 60 127.0.0.1" -PassThru -WindowStyle Hidden
$t0 = Get-Date
while (-not $p.HasExited) {
  if (GameRunning) { Stop-Process -Id $p.Id -Force; "KILLED job $([int]((Get-Date)-$t0).TotalSeconds) s after the game started" | Out-File -Append "$B\wd_test.log"; break }
  Start-Sleep -Seconds 5
}
Start-Sleep -Seconds 1
"job still running: $(-not $p.HasExited)" | Out-File -Append "$B\wd_test.log"
Stop-Process -Id $g.Id -Force -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "$B\wdtest"
"END" | Out-File -Append "$B\wd_test.log"
