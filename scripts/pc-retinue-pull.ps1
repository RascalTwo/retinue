# retinue has ONE writer (the Mac), so this machine is a pure consumer.
# --ff-only is the point: a non-fast-forward means something diverged here that
# should not have, and failing loudly beats silently merging into a consumer.
#
# NOT ErrorActionPreference=Stop: git writes progress to stderr even on success,
# and PowerShell turns native stderr into a terminating error, which logged every
# successful pull as FAILED. The exit code is the truth.
$ErrorActionPreference = "Continue"
# The checkout this script lives in (scripts\..), unless RETINUE_DIR names another.
$repo  = if ($env:RETINUE_DIR) { $env:RETINUE_DIR } else { Split-Path -Parent $PSScriptRoot }
$log   = Join-Path $repo ".retinue-pull.log"
$stamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
# ToString() per line, not Out-String: 2>&1 wraps git's stderr in ErrorRecords,
# and formatting those dumps CategoryInfo and a source excerpt into the log.
$out   = ((git -C $repo pull --ff-only 2>&1 | ForEach-Object { $_.ToString() }) -join " ").Trim()
if ($LASTEXITCODE -eq 0) { Add-Content $log "[$stamp] ok: $out" }
else                     { Add-Content $log "[$stamp] FAILED (exit $LASTEXITCODE): $out" }
