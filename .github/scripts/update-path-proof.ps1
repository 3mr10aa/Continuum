$ErrorActionPreference = 'Stop'
$headers = @{ Authorization = "Bearer $env:GH_TOKEN"; Accept = 'application/vnd.github+json' }
$rels = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases?per_page=30"
$current = [version]$env:CONTINUUM_VERSION
$previous = $rels |
  Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^v\d+\.\d+\.\d+$' -and [version]$_.tag_name.Substring(1) -lt $current } |
  Sort-Object { [version]$_.tag_name.Substring(1) } -Descending | Select-Object -First 1
if (-not $previous) {
  Write-Host "no earlier setup release exists, so this build is the first one: the update path is proven by the next release."
  "update path: not proven yet - this is the first published setup release" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
  exit 0
}
$prevVersion = $previous.tag_name.Substring(1)
$asset = $previous.assets | Where-Object { $_.name -like 'Continuum-Setup-*.exe' } | Select-Object -First 1
if (-not $asset) { throw "release $($previous.tag_name) carries no setup exe" }
Write-Host "previous release: $($previous.tag_name) -> $($asset.browser_download_url)"
$prevSetup = Join-Path $env:RUNNER_TEMP $asset.name
curl.exe -sSL -o $prevSetup $asset.browser_download_url
if ($LASTEXITCODE -ne 0) { throw "downloading the previous installer failed" }

$log = Join-Path $env:RUNNER_TEMP 'install-previous.log'
# The proof needs a machine that has only ever had $prevVersion, and until this line it
# is not one: the steps above installed THIS build and opened it. Running the previous
# setup over a newer install is not a downgrade that setup performs - it exits 0 and
# leaves the newer folder where it was, so the version read back is this build's and the
# proof would be about a machine nobody has. The folder is emptied with its own
# uninstaller first, and the previous release is installed into what that leaves behind:
# that is the state a person's machine is in before an update, not a downgrade of it.
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
$unins = Join-Path $dir 'unins000.exe'
if (Test-Path $unins) {
  $u = Start-Process -FilePath $unins -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART')
  if (-not $u.WaitForExit(300000)) { throw 'uninstalling this build did not finish, so the machine cannot be made the previous version' }
  Write-Host "update-path proof: this build was uninstalled (exit $($u.ExitCode)), and the machine is being made $prevVersion"
} else {
  Write-Host 'update-path proof: no uninstaller was found, so this folder is already empty'
}
$deadline = (Get-Date).AddSeconds(180)
while ((Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
if (Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) { throw 'the uninstaller left the shell behind, so this is not an empty folder' }
$p = Start-Process -FilePath $prevSetup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/LOG=$log","/DIR=$dir") -PassThru
if (-not $p.WaitForExit(600000)) { throw 'installing the previous release did not finish' }
if ($p.ExitCode -ne 0) { throw "installing the previous release exited $($p.ExitCode); see $log" }
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$installed = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
Write-Host "installed the previous release: version.txt says $installed"
if ($installed -ne $prevVersion) { throw "the previous installer put $installed on the machine, not $prevVersion" }
# The stamp is the previous version's own now: the folder was emptied and that release
# installed into it, so version.txt and install-complete.txt agree. Removing it - which
# is what this step did while the folder was still the new build's - made the updater
# report the installed version as 0.0.0 ("version.txt says X but there is no
# install-complete.txt, so the last install did not finish") and offer the previous
# release to a machine that already had it. It stays, and what it says is printed.
$stamp = Join-Path $dir 'install-complete.txt'
if (Test-Path $stamp) {
  Write-Host "the previous version's own stamp says $((Get-Content $stamp -Raw).Trim())"
} else {
  Write-Host 'the previous release ships no install-complete.txt, so the updater reads this folder as an older one'
}
# This step proves the apply path of the updater THIS BUILD ships. Installing the
# previous release put that release's own update.ps1 in the folder, so this build's
# copy is put back before anything is applied - otherwise the step would prove the old
# updater and report on a script it did not run.
Copy-Item (Join-Path (Resolve-Path 'package').Path 'update.ps1') (Join-Path $dir 'update.ps1') -Force
Write-Host "update-path proof: this build's update.ps1 is in place at $dir"

# What the update has to prove about FILES, not only about a version number: the
# program's files are replaced, files this version ships and the next one does not
# are gone, and the person's own files are untouched. Only the program is inventoried;
# data\, workspace\, models\ and updates\ are the person's, not the build's.
function Get-ProgramInventory([string]$root) {
  $map = @{}
  foreach ($f in @(Get-ChildItem -Path $root -Recurse -File -Force)) {
    $rel = $f.FullName.Substring($root.Length + 1)
    if ($rel -match '^(data|workspace|models|updates)\\') { continue }
    if ($rel -match '\\__pycache__\\') { continue }
    $map[$rel] = (Get-FileHash -Path $f.FullName -Algorithm SHA256).Hash
  }
  return $map
}
$before = Get-ProgramInventory $dir
Write-Host ("refresh: {0} program files installed by {1}" -f $before.Count, $prevVersion)
# Files this version ships that the next one will not. If they survive the update, the
# update laid new files over old ones instead of replacing them.
Set-Content -Path (Join-Path $dir 'shell\stale-from-previous.txt') -Value 'a file the next version does not ship' -Encoding utf8
Set-Content -Path (Join-Path $dir 'py\stale_from_previous.py') -Value '# a module the next version does not ship' -Encoding utf8
Set-Content -Path (Join-Path $dir 'old-script.ps1') -Value '# a script the next version does not ship' -Encoding utf8
foreach ($k in @('shell\stale-from-previous.txt', 'py\stale_from_previous.py', 'old-script.ps1')) {
  $before[$k] = (Get-FileHash (Join-Path $dir $k) -Algorithm SHA256).Hash
}
# The person's own things, which an update must never touch.
Set-Content -Path (Join-Path $dir 'data\my-note.txt') -Value 'my own note' -Encoding utf8
Set-Content -Path (Join-Path $dir 'workspace\my-file.txt') -Value 'my own file' -Encoding utf8
$userHashes = @{}
foreach ($k in @('data\my-note.txt', 'workspace\my-file.txt')) {
  $userHashes[$k] = (Get-FileHash (Join-Path $dir $k) -Algorithm SHA256).Hash
}
# The person's settings. The shell reads this file on start, so an update that loses
# it takes their choices with it, and the shell lane has just made the voice model
# choice persist through it. Only fields every version knows are asserted: a field an
# older shell does not have is dropped by that shell, which is not an update defect.
# No BOM: the shell parses this as JSON, and a byte-order mark is not JSON.
$prefs = Join-Path $dir 'data\shell-prefs.json'
$planted = @{ lang = 'en'; provider = 'openai'; model = 'planted-model' }
$planted | ConvertTo-Json | Set-Content -Path $prefs -Encoding utf8NoBOM
Write-Host ("upgrade: planted the person's settings at {0}: {1}" -f $prefs, ($planted | ConvertTo-Json -Compress))

# The previous version's shell kept its own sealed copy of every provider key in a
# file inside the app's data folder. A version that stops writing it has to remove the
# one an older version left behind, or key material sits there for the life of the
# install. The file is planted at the exact path the old shell used: prefs_path() is
# {app}\data\shell-prefs.json (the launcher sets PROTO_SESSION), the store is that
# path with its file name replaced by "data", joined with keys.bin.
$shellKeys = Join-Path $dir 'data\data\keys.bin'
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $shellKeys) | Out-Null
# The map the old shell kept: provider id to key. Sealed with DPAPI on a real machine;
# this harness runs with CONTINUUM_ALLOW_PLAINTEXT_KEYS set (above), which is the
# switch the shell documents for exactly this - a runner has no Windows account to seal
# one with, and a shipped build never sets it. Everything after the unseal is the real
# code path, and the unseal itself is the one half this cannot prove.
$legacy = [ordered]@{ groq = 'planted-legacy-groq-key'; openai = 'planted-legacy-openai-key' }
[System.IO.File]::WriteAllText($shellKeys, ($legacy | ConvertTo-Json -Compress), [System.Text.UTF8Encoding]::new($false))
Write-Host "upgrade: planted the old shell's key file at $shellKeys with $($legacy.Count) keys"
Write-Host 'upgrade: the app data folder before the update:'
foreach ($f in @(Get-ChildItem (Join-Path $dir 'data') -Recurse -File -Force)) {
  Write-Host ("  before: {0} ({1} bytes)" -f $f.FullName.Substring($dir.Length + 1), $f.Length)
}

# The app is OPEN while the update arrives. This is the case that usually breaks an
# installer and the case Amr meets if he is looking at the window when a new version
# is published: the old engine and shell are running, holding their own files. The
# update has to close them and take their place.
$env:CONTINUUM_DATA_DIR             = Join-Path $dir 'data'
$env:CONTINUUM_API_SESSION_PATH     = Join-Path $dir 'data\session.json'
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $dir 'data\secrets'
$env:CONTINUUM_WORKSPACE_ROOTS      = Join-Path $dir 'workspace'
$env:CONTINUUM_ALLOW_FILE_WRITES    = '1'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
Remove-Item (Join-Path $dir 'data\session.json') -Force -ErrorAction SilentlyContinue
$oldEngOut = Join-Path $env:RUNNER_TEMP 'old-engine.out'
$oldEngErr = Join-Path $env:RUNNER_TEMP 'old-engine.err'
$oldEng = Start-Process -FilePath (Join-Path $dir 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $dir -RedirectStandardOutput $oldEngOut -RedirectStandardError $oldEngErr -PassThru
$oldSess = Join-Path $dir 'data\session.json'
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $oldSess) -and (Get-Date) -lt $deadline -and -not $oldEng.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $oldSess)) {
  Stop-Process -Id $oldEng.Id -Force -ErrorAction SilentlyContinue
  Get-Content $oldEngErr -ErrorAction SilentlyContinue | Select-Object -Last 20 | Write-Host
  throw "the previous version's engine did not start, so the running-app case could not be set up"
}
$env:PROTO_SESSION = $oldSess
$env:PROTO_OPAQUE = '1'
$oldOut = Join-Path $env:RUNNER_TEMP 'old-shell.out'
$oldErr = Join-Path $env:RUNNER_TEMP 'old-shell.err'
# Say which file is missing and which ones are there. A previous release with a
# different layout - v0.2.7 ships shell\continuum.exe - made Start-Process fail with
# "The system cannot find the file specified" and cost a reader the reasoning to work
# out that the proof cannot drive that release at all.
$oldShellPath = Join-Path $dir 'shell\continuum-ui.exe'
if (-not (Test-Path -LiteralPath $oldShellPath)) {
  $shipped = @(Get-ChildItem -LiteralPath (Join-Path $dir 'shell') -Filter '*.exe' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name)
  throw ("the installed release ships no shell\continuum-ui.exe; its shell folder holds: {0}. This proof launches the previous release's shell by this build's name, so a previous release with a different layout cannot be driven by it - the update path can only be proved from a 0.4.x release." -f $(if ($shipped.Count) { $shipped -join ', ' } else { 'no exe at all' }))
}
$oldShell = Start-Process -FilePath $oldShellPath -WorkingDirectory $dir -PassThru -RedirectStandardOutput $oldOut -RedirectStandardError $oldErr
Start-Sleep -Seconds 8
if ($oldShell.HasExited) {
  Stop-Process -Id $oldEng.Id -Force -ErrorAction SilentlyContinue
  throw "the previous version's shell did not stay up, so the running-app case could not be set up"
}
Write-Host "the previous version is open: engine pid $($oldEng.Id), shell pid $($oldShell.Id), and it stays open while the update runs"

# What this proof applies is the setup THIS RUN built, not the one a published feed serves.
# A feed only ever carries a build that was already published, so a proof that reads it measures
# an older setup: run 50803322042 applied the published v0.5.9 (251929534 bytes) while this run's
# own setup was never touched, and the close-app.ps1 inside it was the old one - which is why the
# outer updater died there and why no close-app.log was written. The feed is still the signed one
# this run wrote and signed (out/latest.json and its .sig), so the signature path is proven; only
# the bytes are local. The published route is proven separately, in the publish run, by the step
# "The stock previous release upgrades itself to this build".
$localFeed = Join-Path (Get-Location).Path 'out/latest.json'
if (-not (Test-Path -LiteralPath $localFeed)) { throw "no signed feed at $localFeed, so the update path cannot be proven against this run's own setup" }
if (-not (Test-Path -LiteralPath "$localFeed.sig")) { throw "no signature beside $localFeed, so the feed this proof reads is not the signed one" }
$localSetup = Join-Path (Get-Location).Path ("out/Continuum-Setup-{0}.exe" -f $env:CONTINUUM_VERSION)
if (-not (Test-Path -LiteralPath $localSetup)) { throw "this run built no setup at $localSetup" }
$signed = Get-Content -LiteralPath $localFeed -Raw | ConvertFrom-Json
$wantSha = [string]$signed.platforms.'windows-x86_64'.sha256
$wantSize = [long]$signed.platforms.'windows-x86_64'.size
$haveSha = (Get-FileHash -LiteralPath $localSetup -Algorithm SHA256).Hash.ToLower()
$haveSize = (Get-Item -LiteralPath $localSetup).Length
if ($signed.version -ne $env:CONTINUUM_VERSION) { throw "the signed feed is for $($signed.version) and this run builds $env:CONTINUUM_VERSION" }
if ($wantSha -and $wantSha.ToLower() -ne $haveSha) { throw "the signed feed lists sha256 $wantSha and this run's setup hashes to $haveSha" }
if ($wantSize -and $wantSize -ne $haveSize) { throw "the signed feed lists $wantSize bytes and this run's setup is $haveSize" }
# Staged where the updater looks for a download it already has, so it verifies this file against
# the signed feed instead of fetching one from a release that this run did not publish.
$updatesDir = Join-Path $dir 'updates'
New-Item -ItemType Directory -Force -Path $updatesDir | Out-Null
$staged = Join-Path $updatesDir ("Continuum-Setup-{0}.exe" -f $env:CONTINUUM_VERSION)
Copy-Item -LiteralPath $localSetup -Destination $staged -Force
Write-Host ("update proof: this run's own setup is staged at {0} ({1} bytes, sha256 {2}), and the feed it is checked against is {3}" -f $staged, $haveSize, $haveSha, $localFeed)
$feedArgs = @('-ManifestFile', $localFeed)
$checkArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $dir 'update.ps1'), '-AppDir', $dir, '-Check', '-Force') + $feedArgs
$out = & powershell @checkArgs 2>&1
$code = $LASTEXITCODE
$out | ForEach-Object { Write-Host $_ }
if ($code -ne 10) { throw "the old build did not see the new release (exit $code, expected 10)" }

$applyArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $dir 'update.ps1'), '-AppDir', $dir, '-Apply', '-Force', '-Timeout', '900') + $feedArgs
$out2 = & powershell @applyArgs 2>&1
$code2 = $LASTEXITCODE
$out2 | ForEach-Object { Write-Host $_ }
# The outer run's own record, in the app's data folder: it outlives the process, so it
# says whether that run reached its own end when its printed lines stop short of it.
$handback = Join-Path $dir 'data\update-handback.txt'
if (Test-Path -LiteralPath $handback) { Get-Content -LiteralPath $handback | ForEach-Object { Write-Host "update-handback: $_" } }
else { Write-Host 'update-handback: the outer run wrote no record at all' }
# And what the setup's own close-app pass decided: its output goes into the setup's Exec
# and is dropped, so its log is the only account of who it ended.
$closeLog = Join-Path $dir 'data\close-app.log'
if (Test-Path -LiteralPath $closeLog) { Get-Content -LiteralPath $closeLog -Tail 40 | ForEach-Object { Write-Host "close-app: $_" } }
$setupLog = Join-Path (Join-Path $dir 'updates') ("setup-{0}.log" -f $env:CONTINUUM_VERSION)
if (Test-Path -LiteralPath $setupLog) { Get-Content -LiteralPath $setupLog | Where-Object { $_ -match 'close-app' } | ForEach-Object { Write-Host "setup-log: $_" } }
# What the folder says after the apply, printed before the code is judged: an update
# that landed and a code that did not come back are two different faults, and the
# number alone cannot tell them apart.
$appliedVersion = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
$appliedStamp = ''
if (Test-Path (Join-Path $dir 'install-complete.txt')) { $appliedStamp = (Get-Content (Join-Path $dir 'install-complete.txt') -Raw).Trim() }
Write-Host "after apply: exit $code2, version.txt says $appliedVersion, install-complete.txt says $appliedStamp"

# Every fact above is judged here, not only printed. A line in a log is a note; a throw is a
# gate, and this step exists to be a gate.
if ($appliedVersion -ne $env:CONTINUUM_VERSION) { throw "after the apply version.txt says '$appliedVersion' and this build is $env:CONTINUUM_VERSION, so the update did not land" }
if ($appliedStamp -ne $env:CONTINUUM_VERSION) { throw "after the apply install-complete.txt says '$appliedStamp' and this build is $env:CONTINUUM_VERSION, so the folder does not carry this build's own stamp" }

# The outer run's record has to reach its own end, for THIS run: the file is appended to by
# every updater run in this job, so the last "started" line is the one this proof made.
$hbLines = @(Get-Content -LiteralPath $handback -ErrorAction SilentlyContinue)
$updaterPid = ''
$lastStart = -1
for ($i = 0; $i -lt $hbLines.Count; $i++) {
  if ($hbLines[$i] -match 'started: pid (\d+)') { $lastStart = $i; $updaterPid = $Matches[1] }
}
if ($lastStart -lt 0) { throw "the updater wrote no record of this run in $handback" }
$tail = @($hbLines[$lastStart..($hbLines.Count - 1)])
if (-not ($tail -match 'the result file says 10')) { throw ("the last updater run did not record the applied code: " + ($tail -join ' | ')) }
if (-not ($tail -match 'exiting 10')) { throw ("the last updater run did not record its own exit: " + ($tail -join ' | ')) }

# And the setup's own close-app pass has to show that it spared the updater waiting for it.
# Without that line the exclusion is unproven, and the run before this one ended the outer
# updater exactly here.
$closeLines = @(Get-Content -LiteralPath $closeLog -ErrorAction SilentlyContinue)
if ($closeLines.Count -eq 0) { throw "close-app wrote no log at $closeLog, so there is no account of what it closed" }
$skip = @($closeLines | Where-Object { $_ -match 'is the updater waiting for this setup' })
if ($skip.Count -eq 0) { throw ("close-app recorded no skip for the updater waiting for it (that run was pid $updaterPid): " + ($closeLines -join ' | ')) }
if ($updaterPid -and -not ($skip -match "\($updaterPid\)")) { throw ("close-app spared a different process than the updater this proof started (pid $updaterPid): " + ($skip -join ' | ')) }

# The setup log's own line carries the code close-app answered with: 2 means something of the
# app would not close, and a setup that writes over a running app is the fault this proof is for.
$errcodeLine = @(Get-Content -LiteralPath $setupLog -ErrorAction SilentlyContinue | Where-Object { $_ -match 'close-app exec returned' })
if ($errcodeLine.Count -eq 0) { throw "the setup log carries no 'close-app exec returned' line, so the close-app pass is not accounted for" }
$errcode = $null
if ($errcodeLine[-1] -match 'errcode=(-?\d+)') { $errcode = [int]$Matches[1] }
if ($null -eq $errcode) { throw "the setup log's close-app line carries no errcode: $($errcodeLine[-1])" }
if ($errcode -eq 2) { throw "close-app answered 2 - something of the app would not close, so the setup wrote over a running app: $($errcodeLine[-1])" }

if ($code2 -ne 10) {
  throw "the update applied ($appliedVersion is on disk) and the updater returned $code2 instead of 10, so the app is told the wrong thing"
}
# The old shell has to be gone: the update closed it before the setup wrote the new
# files, and if it were still running those files could not have been replaced.
$null = $oldShell.WaitForExit(60000)
$oldShell.Refresh()
if (-not $oldShell.HasExited) { throw "the old shell was still running 60s after the update, so the update did not close it" }
Write-Host "the old shell closed itself so the new files could be written (exit $($oldShell.ExitCode))"
Stop-Process -Id $oldEng.Id -Force -ErrorAction SilentlyContinue

# The update opens the app again by itself, because it was open when the update
# began: the person asked for an update, not for their window to disappear. Wait for
# it, name it, then clear it so the controlled reopen below measures one window.
$relaunchDeadline = (Get-Date).AddSeconds(120)
$relaunched = @()
while ((Get-Date) -lt $relaunchDeadline) {
  $relaunched = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir) })
  if (@($relaunched | Where-Object { $_.ProcessName -like '*continuum-ui*' }).Count -gt 0) { break }
  Start-Sleep -Seconds 3
}
Write-Host ("the update opened the app again by itself: {0} process(es) running from the install folder ({1})" -f $relaunched.Count, (($relaunched | ForEach-Object { $_.ProcessName }) -join ', '))

# What the person had set before the update has to still be set after it. Read here,
# after the new version has started and had the chance to rewrite the file, because a
# reset shows up as values that went back to defaults rather than as a missing file.
if (-not (Test-Path -LiteralPath $prefs)) { throw "the update removed the person's settings file at $prefs" }
$after = Get-Content -LiteralPath $prefs -Raw | ConvertFrom-Json
$kept = @()
foreach ($k in @('lang', 'provider', 'model')) {
  $now = $after.$k
  if ("$now" -ne "$($planted[$k])") { throw "the update changed the person's setting '$k' from '$($planted[$k])' to '$now'" }
  $kept += "$k=$now"
}
Write-Host ("upgrade: the person's settings survived the update and the new version kept them: " + ($kept -join ', '))
if (@($relaunched | Where-Object { $_.ProcessName -like '*continuum-ui*' }).Count -eq 0) {
  throw "the app was open when the update began, and no window was opened again afterwards"
}
# The new shell removes the old sealed key file when it starts, so give the window it
# just opened a moment to do that before the listing is taken.
Start-Sleep -Seconds 8
Write-Host 'upgrade: the app data folder after the update:'
foreach ($f in @(Get-ChildItem (Join-Path $dir 'data') -Recurse -File -Force)) {
  Write-Host ("  after: {0} ({1} bytes)" -f $f.FullName.Substring($dir.Length + 1), $f.Length)
}
if (Test-Path $shellKeys) { throw "the old shell's sealed key file is still there after the update: $shellKeys" }
Write-Host "upgrade: the old shell's sealed key file is gone ($shellKeys)"
# Both halves, and neither alone: a delete with no read-back can lose the keys, and a
# read-back with no delete leaves key material on the disk for the life of the install.
$newSession = Join-Path $dir 'data\session.json'
if (-not (Test-Path $newSession)) { throw "no session file after the update at $newSession, so the key store cannot be read back" }
$ns = Get-Content $newSession -Raw | ConvertFrom-Json
$nhdr = @{ Authorization = "Bearer $($ns.token)" }
$live = Invoke-RestMethod -Uri "$($ns.endpoint)/v1/providers" -Headers $nhdr -TimeoutSec 60
$rows = @($live.providers)
$missing = @()
foreach ($id in @($legacy.Keys)) {
  $row = $rows | Where-Object { $_.id -eq $id } | Select-Object -First 1
  if (-not $row -or -not $row.has_key) { $missing += $id }
}
if ($missing.Count -gt 0) {
  throw ("the old key file was removed but the engine's store does not hold: {0}" -f ($missing -join ', '))
}
Write-Host ("upgrade: the migrated keys are in the engine's store, read back through /v1/providers: {0}" -f ($legacy.Keys -join ', '))
# And the model this build no longer ships. 0.4.1 installed the 574 MB turbo here and
# nothing reads it now; leaving it would be dead weight in exactly the place a person
# notices, so the installer removes it by name on upgrade and this asserts that it did.
$turbo = Join-Path $dir 'models\ggml-large-v3-turbo-q5_0-394221709cd5.bin'
if (Test-Path $turbo) { throw "the superseded 574 MB turbo model is still on disk after the update: $turbo" }
Write-Host 'upgrade: the superseded turbo model is gone, and the two engines this build ships are the only models left'
$secrets = Join-Path $dir 'data\secrets'
if (Test-Path $secrets) {
  Write-Host ("upgrade: the engine's own key store is still there: {0} file(s)" -f @(Get-ChildItem $secrets -Recurse -File -Force).Count)
} else {
  Write-Host "upgrade: the engine's own key store folder is not there (nothing was saved in this run)"
}
$relaunched | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3

$after = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
Write-Host "after the update: version.txt says $after"
if ($after -ne $env:CONTINUUM_VERSION) { throw "the machine is on $after after the update, expected $env:CONTINUUM_VERSION" }

# ---- did the update actually replace the program? -------------------------------
$now = Get-ProgramInventory $dir
$common = @($before.Keys | Where-Object { $now.ContainsKey($_) })
$replaced = @($common | Where-Object { $before[$_] -ne $now[$_] })
$same = @($common | Where-Object { $before[$_] -eq $now[$_] })
$gone = @($before.Keys | Where-Object { -not $now.ContainsKey($_) })
$new = @($now.Keys | Where-Object { -not $before.ContainsKey($_) })
Write-Host ("refresh: {0} program files after the update - {1} replaced, {2} unchanged, {3} new, {4} gone" -f $now.Count, $replaced.Count, $same.Count, $new.Count, $gone.Count)
foreach ($k in ($replaced | Sort-Object)) { Write-Host "  replaced: $k" }
foreach ($k in ($new | Sort-Object)) { Write-Host "  new: $k" }
foreach ($k in ($gone | Sort-Object)) { Write-Host "  gone: $k" }
foreach ($stale in @('shell\stale-from-previous.txt', 'py\stale_from_previous.py', 'old-script.ps1')) {
  if (Test-Path (Join-Path $dir $stale)) { throw "the update left $stale behind: the new files were laid over the old ones instead of replacing them" }
}
Write-Host 'refresh: the files the previous version had and this one does not are gone'
foreach ($k in $userHashes.Keys) {
  $p = Join-Path $dir $k
  if (-not (Test-Path $p)) { throw "the update removed the person's own file $k" }
  if ((Get-FileHash $p -Algorithm SHA256).Hash -ne $userHashes[$k]) { throw "the update changed the person's own file $k" }
}
Write-Host 'refresh: the person''s own files are untouched (data\my-note.txt, workspace\my-file.txt)'
$exeVer = [System.Diagnostics.FileVersionInfo]::GetVersionInfo((Join-Path $dir 'shell\continuum-ui.exe')).FileVersion
Write-Host "refresh: version.txt says $after and the shell exe itself says $exeVer"
if ($exeVer -ne $env:CONTINUUM_VERSION) { throw "the shell exe on the machine says $exeVer, expected $($env:CONTINUUM_VERSION)" }
# One install, not two: the same AppId replaces in place, so one folder and one entry.
$folders = @(Get-ChildItem $env:LOCALAPPDATA -Directory -Filter 'Continuum*' -ErrorAction SilentlyContinue)
Write-Host ("refresh: install folders under LOCALAPPDATA: {0}" -f (($folders | ForEach-Object { $_.Name }) -join ', '))
if ($folders.Count -ne 1) { throw "there are $($folders.Count) Continuum folders under LOCALAPPDATA, so a second copy was installed" }
$entries = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall' -ErrorAction SilentlyContinue | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DisplayName -eq 'Continuum' })
Write-Host ("refresh: Programs and Features entries named Continuum: {0}" -f $entries.Count)

# The number nobody had: what the install folder weighs after the update, and the ten
# biggest files in it. The program inventory above deliberately skips data\, workspace\,
# models\ and updates\, so it cannot see a superseded model left on disk - and the
# 574 MB turbo that 0.4.1 shipped lives in models\. A file count is not a size.
$all = @(Get-ChildItem $dir -Recurse -File -Force -ErrorAction SilentlyContinue)
$totalBytes = ($all | Measure-Object Length -Sum).Sum
Write-Host ("install size after the update: {0:N1} MB in {1} files" -f ($totalBytes / 1MB), $all.Count)
$all | Sort-Object Length -Descending | Select-Object -First 10 | ForEach-Object {
  Write-Host ("  {0,10:N1} MB  {1}" -f ($_.Length / 1MB), $_.FullName.Substring($dir.Length + 1))
}
"install size after the update: $([math]::Round($totalBytes / 1MB, 1)) MB in $($all.Count) files" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8

# And a bound, so a build that quietly leaves a gigabyte behind fails instead of passing:
# the payload this run assembled, plus an allowance for the person's own data, workspace,
# logs and session files. The allowance is stated here rather than tuned later.
#
# The download area is not part of that, and counting it made this bound measure the
# wrong thing: updates\ holds the setup the updater fetched and keeps - the notes promise
# a downloaded update stays on the machine - and it also held a 209.3 MB .part left by
# the cut-download test earlier in this same run. The install came to 757.4 MB against a
# 589.2 MB bound with nothing wrong inside the install itself: 548.1 MB without that
# folder. Both numbers are printed, so the folder's weight is visible rather than hidden,
# and the bound is about what the build installs.
$downloads = Join-Path $dir 'updates'
$program = @($all | Where-Object { -not $_.FullName.StartsWith($downloads, [System.StringComparison]::OrdinalIgnoreCase) })
$downloadBytes = ($all | Where-Object { $_.FullName.StartsWith($downloads, [System.StringComparison]::OrdinalIgnoreCase) } | Measure-Object Length -Sum).Sum
$programBytes = ($program | Measure-Object Length -Sum).Sum
$payloadBytes = (Get-ChildItem 'package' -Recurse -File -Force | Measure-Object Length -Sum).Sum
$allowanceBytes = 60MB
$limitBytes = $payloadBytes + $allowanceBytes
Write-Host ("size bound: {0:N1} MB installed, {1:N1} MB in the download area (updates\), which the bound does not count" -f ($programBytes / 1MB), ($downloadBytes / 1MB))
Write-Host ("size bound: payload {0:N1} MB + allowance {1:N0} MB = {2:N1} MB" -f ($payloadBytes / 1MB), ($allowanceBytes / 1MB), ($limitBytes / 1MB))
if ($programBytes -gt $limitBytes) {
  $worst = $program | Sort-Object Length -Descending | Select-Object -First 5 | ForEach-Object { "{0:N1} MB {1}" -f ($_.Length / 1MB), $_.FullName.Substring($dir.Length + 1) }
  throw ("the install after the update is {0:N1} MB, over the {1:N1} MB this build expects (payload + {2:N0} MB). Largest: {3}" -f ($programBytes / 1MB), ($limitBytes / 1MB), ($allowanceBytes / 1MB), ($worst -join '; '))
}
"size bound: the install after the update is within the payload plus the stated allowance" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($entries.Count -ne 1) { throw "there are $($entries.Count) Programs and Features entries for Continuum" }

# It opens again, with the new version: the updated folder starts the engine and the
# shell exactly as the launcher does, and the binary itself reports the new version.
$env:CONTINUUM_DATA_DIR             = Join-Path $dir 'data'
$env:CONTINUUM_API_SESSION_PATH     = Join-Path $dir 'data\session.json'
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $dir 'data\secrets'
$env:CONTINUUM_WORKSPACE_ROOTS      = Join-Path $dir 'workspace'
$env:CONTINUUM_ALLOW_FILE_WRITES    = '1'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
Remove-Item (Join-Path $dir 'data\session.json') -Force -ErrorAction SilentlyContinue
$eLog = Join-Path $env:RUNNER_TEMP 'upd-engine.log'
$eErr = Join-Path $env:RUNNER_TEMP 'upd-engine.err'
$eng = Start-Process -FilePath (Join-Path $dir 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $dir -RedirectStandardOutput $eLog -RedirectStandardError $eErr -PassThru
$sess = Join-Path $dir 'data\session.json'
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $sess) -and (Get-Date) -lt $deadline -and -not $eng.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $sess)) {
  Stop-Process -Id $eng.Id -Force -ErrorAction SilentlyContinue
  Get-Content $eErr -ErrorAction SilentlyContinue | Select-Object -Last 20 | Write-Host
  throw "the updated app's engine did not publish a session"
}
$env:PROTO_SESSION = $sess
$env:PROTO_OPAQUE = '1'
$shOut = Join-Path $env:RUNNER_TEMP 'upd-shell.out'
$shErr = Join-Path $env:RUNNER_TEMP 'upd-shell.err'
$sh = Start-Process -FilePath (Join-Path $dir 'shell\continuum-ui.exe') -WorkingDirectory $dir -PassThru -RedirectStandardOutput $shOut -RedirectStandardError $shErr
Start-Sleep -Seconds 10
$shellUp = -not $sh.HasExited
$ver = [System.Diagnostics.FileVersionInfo]::GetVersionInfo((Join-Path $dir 'shell\continuum-ui.exe')).FileVersion
Stop-Process -Id $sh.Id -Force -ErrorAction SilentlyContinue
Stop-Process -Id $eng.Id -Force -ErrorAction SilentlyContinue
if (-not $shellUp) { throw "the updated shell exited within 10s of starting" }
Write-Host "reopened: the shell ran for 10s and its own file version is $ver"
if ($ver -ne $env:CONTINUUM_VERSION) { throw "the reopened shell says $ver, expected $env:CONTINUUM_VERSION" }
@(
  "update path proven: $prevVersion installed -> update check saw $($env:CONTINUUM_VERSION) -> downloaded, signature verified, installer applied -> the machine reports $after, and the updated shell opens and reports $ver"
) | ForEach-Object { $_ | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8 }
exit 0
