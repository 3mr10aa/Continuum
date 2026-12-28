$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
# The same copy the download-only step puts in place: this build's updater, because the
# previous release's knows nothing of -Download and would fail on the switch.
Copy-Item (Join-Path (Resolve-Path 'package').Path 'update.ps1') (Join-Path $dir 'update.ps1') -Force
$updater = Join-Path $dir 'update.ps1'
$statePath = Join-Path $dir 'data\update-state.json'
$stamp = Join-Path $dir 'version.txt'
$sentinel = Join-Path $dir 'install-complete.txt'
$installed = (Get-Content $stamp -Raw).Trim()
if (-not (Test-Path $statePath)) { throw "the download step left no update-state.json to work from" }
# The state the download step left, read once and kept: the checks below rewrite this
# file, and part three is about the setup that is already on disk, not about whatever
# the last check wrote over it.
$state0 = Get-Content $statePath -Raw | ConvertFrom-Json
$setup = [string]$state0.setup
if (-not $setup -or -not (Test-Path $setup)) {
  throw "the download step left no downloaded setup to fail on: the state names '$setup'"
}
# The machine here is a stable one - version.txt says this build, with no prerelease
# marker - so a stable feed is all it may see, and while this build is a prerelease the
# feed it must be asked is the proof feed by name, the way the steps either side of this
# one ask it. Without that the checks below answered about 0.5.2 and the answers were
# compared against this build.
$feedArgs = @()
if (-not $env:PROOF_FEED -and $env:PROOF_FEED_DEFAULT) { $env:PROOF_FEED = $env:PROOF_FEED_DEFAULT }
if ($env:PROOF_FEED) {
  $feedArgs = @('-Feed', $env:PROOF_FEED)
  Write-Host "failure paths: asking $($env:PROOF_FEED) instead of the default feed"
}

# 1. THE POWER-LOSS CASE. version.txt is written before the payload finishes, so a cut
# leaves a folder that claims the new version and holds half of it. The updater must not
# answer "up to date" for that folder: it must offer the update again.
Copy-Item $stamp (Join-Path $env:RUNNER_TEMP 'stamp.backup') -Force
Set-Content -Path $stamp -Value $env:CONTINUUM_VERSION -Encoding ascii -NoNewline
Remove-Item $sentinel -Force -ErrorAction SilentlyContinue
$out = & powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $updater -AppDir $dir -Check -Force @feedArgs 2>&1 | Out-String
$code = $LASTEXITCODE
Write-Host $out
if ($out -notmatch 'install-complete.txt') { throw "a cut install was not named: the updater believed a stamp with no sentinel" }
if ($code -ne 10) { throw "a cut install answered $code, expected 10: the updater called a half-written folder up to date" }
Write-Host "cut install: version.txt claims $env:CONTINUUM_VERSION with no sentinel, and the update is offered again"
Copy-Item (Join-Path $env:RUNNER_TEMP 'stamp.backup') $stamp -Force

# 2. ONE UPDATER AT A TIME. While another process holds the lock, a second updater does
# nothing rather than sharing the .part file and the state file with it.
$lockPath = Join-Path $dir 'data\update.lock'
$held = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
try {
  $out2 = & powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $updater -AppDir $dir -Check -Force @feedArgs 2>&1 | Out-String
  $code2 = $LASTEXITCODE
  Write-Host $out2
  if ($code2 -ne 0) { throw "a second updater exited $code2 while the lock was held, expected 0" }
  if ($out2 -notmatch 'holds the lock') { throw "a second updater did not say it was locked out" }
  Write-Host "lock: a second updater left quietly while the first held it"
} finally { $held.Dispose() }

# 3. A FAILED APPLY. The setup is held open with no sharing, so the apply cannot replace
# or re-fetch it - the same shape as a setup quarantined or deleted between the hash check
# and the launch. The old version must stay installed, the download must survive, the
# reason must reach the state file, and the window the apply closed must come back.
# The checks above rewrote the state file; the apply below is about the download the
# previous step made, so the state that describes it is put back first. Without this the
# apply was asked to fail on a download the state file no longer named.
$state0 | ConvertTo-Json -Depth 6 | Set-Content -Path $statePath -Encoding utf8NoBOM
$bat = Join-Path $dir 'Continuum.bat'
$session = Join-Path $dir 'data\session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$env:PROTO_SESSION = $session
$app = Start-Process -FilePath $bat -PassThru
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {
  if (@(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like '*continuum-ui*' }).Count -gt 0) { break }
  Start-Sleep -Seconds 2
}
$before = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like '*continuum-ui*' }).Count
if ($before -eq 0) { throw "the app did not open, so a failed apply has nothing to reopen" }
# The feed for this case must name the setup the hold is on. With the published feed the
# updater was offered v0.5.5, fetched it - a file nobody was holding - and applied it:
# run 50848554905 printed "update: applied 0.5.5" and exited 10 where this case expects
# 2. The run's own signed feed names this build's setup, which is the file held open, so
# the failure the case claims is the failure that happens.
$localFeed = Join-Path (Get-Location).Path 'out/latest.json'
$failArgs = $feedArgs
if (Test-Path -LiteralPath $localFeed) { $failArgs = @('-ManifestFile', $localFeed) }
$hold = [System.IO.File]::Open($setup, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::None)
try {
  $out3 = & powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $updater -AppDir $dir -Apply -Force -Timeout 60 @failArgs 2>&1 | Out-String
  $code3 = $LASTEXITCODE
  Write-Host $out3
  if ($code3 -ne 2) { throw "the failed apply exited $code3, expected 2" }
} finally { $hold.Dispose() }
Start-Sleep -Seconds 5
$after = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like '*continuum-ui*' }).Count
$still = (Get-Content $stamp -Raw).Trim()
$state2 = Get-Content $statePath -Raw | ConvertFrom-Json
if ($still -ne $installed) { throw "version.txt says $still after a failed apply, expected $installed" }
if (-not $state2.ready) { throw "the state file lost the downloaded update after a failed apply" }
if (-not $state2.last_error) { throw "the state file does not say why the apply failed" }
if (-not (Test-Path $setup)) { throw "the downloaded setup was removed by a failed apply" }
if ($after -eq 0) { throw "the app that the failed apply closed was not opened again" }
Write-Host "failed apply: still $still on disk, download kept, last_error written, and $after shell process(es) running again"
"failed apply: old version kept, download kept, reason recorded, window reopened" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
Remove-Item Env:PROTO_SESSION -ErrorAction SilentlyContinue
# Leave the folder ready for the update-path step: the old version installed, and the
# downloaded update still on disk for that step's -Apply to reuse.
Start-Sleep -Seconds 2
# The failure-path runs above are supposed to come back non-zero - that is the answer
# this step asked for - and the last of them must not become the step's own exit code.
# Every assertion has already passed or thrown.
exit 0
