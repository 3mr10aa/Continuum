$ErrorActionPreference = 'Stop'
$headers = @{ Authorization = "Bearer $env:GH_TOKEN"; Accept = 'application/vnd.github+json' }
$rels = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases?per_page=30"
$current = [version]$env:CONTINUUM_VERSION
$previous = $rels |
  Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^v\d+\.\d+\.\d+$' -and [version]$_.tag_name.Substring(1) -lt $current } |
  Sort-Object { [version]$_.tag_name.Substring(1) } -Descending | Select-Object -First 1
if (-not $previous) {
  Write-Host "no earlier setup release exists, so there is no older version to download an update for"
  exit 0
}
$prevVersion = $previous.tag_name.Substring(1)
$asset = $previous.assets | Where-Object { $_.name -like 'Continuum-Setup-*.exe' } | Select-Object -First 1
if (-not $asset) { throw "release $($previous.tag_name) carries no setup exe" }
$prevSetup = Join-Path $env:RUNNER_TEMP $asset.name
curl.exe -sSL -o $prevSetup $asset.browser_download_url
if ($LASTEXITCODE -ne 0) { throw "downloading the previous installer failed" }
$log = Join-Path $env:RUNNER_TEMP 'install-previous-for-download.log'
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
  Write-Host "download-only proof: this build was uninstalled (exit $($u.ExitCode)), and the machine is being made $prevVersion"
} else {
  Write-Host 'download-only proof: no uninstaller was found, so this folder is already empty'
}
$deadline = (Get-Date).AddSeconds(180)
while ((Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
if (Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) { throw 'the uninstaller left the shell behind, so this is not an empty folder' }
$p = Start-Process -FilePath $prevSetup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/LOG=$log","/DIR=$dir") -PassThru
if (-not $p.WaitForExit(600000)) { throw 'installing the previous release did not finish' }
if ($p.ExitCode -ne 0) { throw "installing the previous release exited $($p.ExitCode); see $log" }
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$installed = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
if ($installed -ne $prevVersion) {
  # This assertion failed on the 0.5.9 publish run and said only "the previous installer put
  # 0.5.9 on the machine, not 0.5.5": a red that names a symptom and hides the cause. Everything
  # the setup itself wrote is printed here before the throw - its exit code, its own log, and
  # the file the assertion read.
  Write-Host "diagnose: the previous setup exited $($p.ExitCode)"
  Write-Host "diagnose: $prevSetup is $((Get-Item $prevSetup).Length) bytes, sha256 $((Get-FileHash $prevSetup -Algorithm SHA256).Hash.ToLower())"
  $v = Get-Item (Join-Path $dir 'version.txt') -ErrorAction SilentlyContinue
  if ($v) { Write-Host ("diagnose: version.txt says '{0}', {1} bytes, written {2}" -f (Get-Content $v.FullName -Raw).Trim(), $v.Length, $v.LastWriteTime) } else { Write-Host 'diagnose: there is no version.txt in the install folder' }
  $running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') })
  Write-Host ("diagnose: {0} process(es) from the install folder are running: {1}" -f $running.Count, (($running | ForEach-Object { "$($_.ProcessName)($($_.Id))" }) -join ', '))
  if (Test-Path $log) {
    Write-Host 'diagnose: --- the setup log, last 80 lines ---'
    Get-Content $log -Tail 80 | ForEach-Object { Write-Host $_ }
    Write-Host 'diagnose: --- end of the setup log ---'
    Get-Content $log -Tail 80 | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
  } else { Write-Host "diagnose: the setup wrote no log at $log" }
  throw "the previous installer put $installed on the machine, not $prevVersion"
}
Remove-Item (Join-Path $dir 'data\update-state.json') -Force -ErrorAction SilentlyContinue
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
# The installed previous release carries ITS OWN updater, which knows nothing of
# -Download. What is being proved is the updater this build ships, so that copy is the
# one that runs here - and that is also the honest limit of the change: the first
# arrival of it is installed by the old launcher, and the asking begins after it.
Copy-Item (Join-Path (Resolve-Path 'package').Path 'update.ps1') (Join-Path $dir 'update.ps1') -Force
Write-Host "download-only proof: this build's update.ps1 is in place at $dir"
Write-Host "download-only proof: $installed installed, this build is $env:CONTINUUM_VERSION"

# The app that is open while the update arrives. It must still be open afterwards.
$exe = Join-Path $dir 'shell\continuum-ui.exe'
$bat = Join-Path $dir 'Continuum.bat'
$session = Join-Path $dir 'data\session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$env:PROTO_SESSION = $session
$app = Start-Process -FilePath $bat -PassThru
$deadline = (Get-Date).AddSeconds(120)
$up = $false
while ((Get-Date) -lt $deadline) {
  $shell = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like '*continuum-ui*' })
  if ($shell.Count -gt 0) { $up = $true; break }
  Start-Sleep -Seconds 2
}
if (-not $up) { throw "the previous version did not open, so there is nothing for the download to leave alone" }
$shellPid = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like '*continuum-ui*' })[0].Id
Write-Host "download-only proof: the previous version is open, shell pid $shellPid"

# The download half, run on its own so its exit code can be read.
#
# Pointed at this build's own feed by name. The machine under it is a $prevVersion
# machine, and a stable copy is offered stable releases only - so while this build is a
# prerelease it cannot see it, which is the rule working rather than a fault. Asking the
# default feed here proved $prevVersion downloading $prevVersion and then compared that
# against this build's version: a step that could only be green in a publishing run, and
# that read as proof of a download it had not made. The feed is the same one the
# update-path proof below asks, from the run's input or from the prerelease feed the
# publish step wrote, so what is proved is an installed $prevVersion downloading THIS
# build and stopping there.
$updater = Join-Path $dir 'update.ps1'
# The bytes and the feed are both this run's own: out/latest.json is signed by the step
# above, and its url is pointed at the setup this run built, on this machine. A
# published feed carries only builds that were already published, so a 0.6.0 machine
# read the newest stable (v0.5.5), answered "up to date" and failed this step for a
# reason that is not a fault (run 50814613795). The download itself is untouched: the
# updater's WebClient reads a file:// URI, writes the .part, hashes it, renames it and
# writes the same state file.
$proofFeed = Join-Path (Get-Location).Path 'out/latest-proof.json'
$setupOut = (Resolve-Path ("out/Continuum-Setup-{0}.exe" -f $env:CONTINUUM_VERSION)).Path
$proofManifest = Get-Content -LiteralPath (Join-Path (Get-Location).Path 'out/latest.json') -Raw | ConvertFrom-Json
$proofManifest.platforms.'windows-x86_64'.url = ([System.Uri]$setupOut).AbsoluteUri
$proofManifest | ConvertTo-Json -Depth 6 | Set-Content -Path $proofFeed -Encoding utf8NoBOM
if (-not $env:CONTINUUM_UPDATE_SIGNING_KEY) { throw "the update-signing key is not set, so the feed this proof reads cannot be signed" }
python -m pip install --disable-pip-version-check --quiet cryptography
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build-signing-key.pem'), ($env:CONTINUUM_UPDATE_SIGNING_KEY.TrimEnd() + "`n"), [System.Text.UTF8Encoding]::new($false))
try {
  python installer/sign-manifest.py --key build-signing-key.pem --manifest $proofFeed --out "$proofFeed.sig"
  if ($LASTEXITCODE -ne 0) { throw "signing the proof feed failed with $LASTEXITCODE" }
} finally {
  Remove-Item 'build-signing-key.pem' -Force -ErrorAction SilentlyContinue
}
Write-Host ("download-only proof: this run's own setup at {0}, read through the signed feed {1}" -f $setupOut, $proofFeed)
$feedArgs = @('-ManifestFile', $proofFeed)
$dlArgs = @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',$updater,'-AppDir',$dir,'-Download','-Force','-Timeout','900') + $feedArgs
$out = & powershell @dlArgs 2>&1 | Out-String
$code = $LASTEXITCODE
Write-Host $out
if ($code -ne 10) { throw "the download half returned $code, expected 10 (an update was found and downloaded)" }
if ($out -notmatch 'ready-to-apply') { throw "the download half did not report a downloaded update" }

$statePath = Join-Path $dir 'data\update-state.json'
if (-not (Test-Path $statePath)) { throw "no update-state.json was written, so the app has nothing to offer" }
$state = Get-Content $statePath -Raw | ConvertFrom-Json
foreach ($f in @('last_check','latest','ready','setup','sha256','size','downloaded_at','complete')) {
  if (-not ($state.PSObject.Properties.Name -contains $f)) { throw "update-state.json has no '$f' field" }
}
if ($state.ready -ne $env:CONTINUUM_VERSION) { throw "update-state.json says ready='$($state.ready)', expected $env:CONTINUUM_VERSION" }
if ($state.complete -ne $true) { throw "update-state.json does not say the download completed" }
if (-not (Test-Path $state.setup)) { throw "update-state.json names $($state.setup), which is not on disk" }
$gotSize = (Get-Item $state.setup).Length
$gotSha = (Get-FileHash $state.setup -Algorithm SHA256).Hash.ToLower()
if ($gotSize -ne [long]$state.size) { throw "the downloaded setup is $gotSize bytes, the state says $($state.size)" }
if ($gotSha -ne ([string]$state.sha256).ToLower()) { throw "the downloaded setup's sha256 is $gotSha, the state says $($state.sha256)" }
Write-Host ("download-only proof: ready {0}, {1} bytes, sha256 {2}" -f $state.ready, $gotSize, $gotSha)

# Nothing installed, and nothing closed.
$still = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
if ($still -ne $prevVersion) { throw "version.txt says $still after a download: the update installed itself" }
if (-not (Get-Process -Id $shellPid -ErrorAction SilentlyContinue)) { throw "the shell that was open was closed by a download" }
Write-Host "download-only proof: still $still on disk, shell $shellPid still running - the download installed nothing and closed nothing"
"download-only: $env:CONTINUUM_VERSION downloaded and verified ($gotSize bytes, sha256 $gotSha), $still still installed, the open shell was not closed" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8

# Leave the machine as the next proof step expects it: the old version installed, the
# app closed, and the downloaded update still on disk for that step's -Apply to reuse.
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
Remove-Item Env:PROTO_SESSION -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
# The updater's own exit code is the answer this step asked for - 10 means an update was
# found and downloaded - and it must not become this step's verdict. Every assertion
# above has already passed or thrown. Without this line the wrapper handed the child's
# 10 to the runner as the step's exit code: the proof printed green, line for line, and
# the step was red above it, which is a red that says nothing about the build.
exit 0
