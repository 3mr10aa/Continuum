$ErrorActionPreference = 'Stop'
$headers = @{ Authorization = "Bearer $env:GH_TOKEN"; Accept = 'application/vnd.github+json' }
$rels = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases?per_page=30"
$current = [version]$env:CONTINUUM_VERSION
$previous = $rels |
  Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^v\d+\.\d+\.\d+$' -and [version]$_.tag_name.Substring(1) -lt $current } |
  Sort-Object { [version]$_.tag_name.Substring(1) } -Descending | Select-Object -First 1
if (-not $previous) { Write-Host "no earlier stable release exists"; exit 0 }
$stableThis = @($rels | Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -eq "v$env:CONTINUUM_VERSION" -and (@($_.assets) | Where-Object { $_.name -eq 'latest.json' }) }).Count -gt 0
if (-not $stableThis) {
  Write-Host "SKIPPED: v$env:CONTINUUM_VERSION is not a stable release yet, and a stable build does not see a prerelease."
  Write-Host "SKIPPED: this claim is proved by the run made after the promote, not by this one."
  "stock upgrade: SKIPPED - this build is a prerelease, so the build on his machine cannot see it yet" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
  exit 0
}
$prevVersion = $previous.tag_name.Substring(1)
$asset = $previous.assets | Where-Object { $_.name -like 'Continuum-Setup-*.exe' } | Select-Object -First 1
if (-not $asset) { throw "release $($previous.tag_name) carries no setup exe" }
$prevSetup = Join-Path $env:RUNNER_TEMP $asset.name
curl.exe -sSL -o $prevSetup $asset.browser_download_url
if ($LASTEXITCODE -ne 0) { throw "downloading the previous installer failed" }
$log = Join-Path $env:RUNNER_TEMP 'stock-install.log'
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
  Write-Host "stock upgrade: this build was uninstalled (exit $($u.ExitCode)), and the machine is being made $prevVersion"
} else {
  Write-Host 'stock upgrade: no uninstaller was found, so this folder is already empty'
}
$deadline = (Get-Date).AddSeconds(180)
while ((Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
if (Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) { throw 'the uninstaller left the shell behind, so this is not an empty folder' }
$p = Start-Process -FilePath $prevSetup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/LOG=$log","/DIR=$dir") -PassThru
if (-not $p.WaitForExit(600000)) { throw 'installing the stock previous release did not finish' }
if ($p.ExitCode -ne 0) { throw "installing the stock previous release exited $($p.ExitCode); see $log" }
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$installed = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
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

# Nothing of ours is added. If either of these exists, the step is proving itself.
Remove-Item (Join-Path $dir 'data\update-state.json') -Force -ErrorAction SilentlyContinue
Get-ChildItem (Join-Path $dir 'updates') -Filter '*.exe' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
$shipped = (Get-FileHash (Join-Path $dir 'update.ps1') -Algorithm SHA256).Hash
$ours = (Get-FileHash (Join-Path 'package' 'update.ps1') -Algorithm SHA256).Hash
if ($shipped -eq $ours) { throw "the installed updater is this build's, not the stock one: the step would be proving the wrong thing" }
Write-Host "stock upgrade: $installed is installed with its own update.ps1 ($shipped), and this build's is $ours"

# The list endpoint, not only the release itself. The stock copy resolves its feed from
# releases?per_page=40, and that answer can lag a PATCH by a few seconds: the check that
# ran 24 seconds after the promote still saw this tag as a prerelease, skipped it, and
# picked 0.5.2 - the update was never offered because the list had not caught up. The
# proof waits for the list itself to report this tag as published.
$seen = @()
for ($i = 0; $i -lt 60; $i++) {
  $list = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases?per_page=40"
  $seen = @($list | Where-Object { $_.tag_name -eq "v$env:CONTINUUM_VERSION" -and -not $_.prerelease -and -not $_.draft })
  if ($seen.Count -gt 0) { break }
  Start-Sleep -Seconds 3
}
if ($seen.Count -eq 0) { throw "the release list still reports v$env:CONTINUUM_VERSION as a prerelease, so the stock copy cannot see it and this proof cannot run" }
Write-Host "stock upgrade: the release list reports v$env:CONTINUUM_VERSION as a published release, which is what the stock updater reads"

# What the shortcut does: the launcher, on its own, with no arguments from us.
$vbs = Join-Path $dir 'Continuum.vbs'
if (-not (Test-Path $vbs)) { throw "the install has no Continuum.vbs, so there is no shortcut path to run" }
# A real machine starts the shortcut from Explorer. Here the step runs under PowerShell 7,
# and the launcher hands its environment down to Windows PowerShell 5.1, which then
# inherits PowerShell 7's PSModulePath and cannot find its own Get-FileHash: the stock copy
# failed on exactly that in this run - 'The term Get-FileHash is not recognized' - after
# its download had completed. The module path is set to what a machine started from
# Explorer gives the launcher, so the proof measures the product and not this runner's
# parent process.
$env:PSModulePath = @(
  (Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'),
  (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\Modules')
) -join ';'
Write-Host "stock upgrade: the launcher is started with a machine's own module path, so Windows PowerShell finds its own cmdlets"
$started = Get-Date
Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList @("`"$vbs`"") | Out-Null
$deadline = (Get-Date).AddSeconds(1200)
$now = $installed
while ((Get-Date) -lt $deadline) {
  Start-Sleep -Seconds 10
  # version.txt is gone for a moment while the installer replaces the files, and a
  # missing file here is the install in progress rather than a failure: the first run of
  # this loop died two seconds in, on exactly that, with the install already underway.
  $now = $installed
  try { $now = (Get-Content (Join-Path $dir 'version.txt') -Raw -ErrorAction Stop).Trim() } catch { }
  if ($now -eq $env:CONTINUUM_VERSION) { break }
  $check = Get-Content (Join-Path $dir 'data\update-check.log') -Raw -ErrorAction SilentlyContinue
  $apply = Get-Content (Join-Path $dir 'data\update-apply.log') -Raw -ErrorAction SilentlyContinue
  if ($apply -match 'error') { Write-Host $apply }
}
$elapsed = [int]((Get-Date) - $started).TotalSeconds
Write-Host "stock upgrade: after $elapsed seconds version.txt says $now"
if ($now -ne $env:CONTINUUM_VERSION) {
  Write-Host "--- update-check.log ---"; Get-Content (Join-Path $dir 'data\update-check.log') -ErrorAction SilentlyContinue | Select-Object -Last 20
  Write-Host "--- update-apply.log ---"; Get-Content (Join-Path $dir 'data\update-apply.log') -ErrorAction SilentlyContinue | Select-Object -Last 30
  throw "the stock $installed did not upgrade itself to $env:CONTINUUM_VERSION; it is $now after $elapsed seconds"
}
# And the app is back: the setup's relaunch, on the new version.
$up = $false
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
  if (@(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like '*continuum-ui*' }).Count -gt 0) { $up = $true; break }
  Start-Sleep -Seconds 3
}
if (-not $up) { throw "the stock upgrade installed $env:CONTINUUM_VERSION but no window came back" }
Write-Host "stock upgrade: the build on his machine installed this one by itself and the window came back"
# And the app's own record of what it did, so "it upgraded itself" is not taken on the
# strength of a version number: the download, the verify and the apply are its lines.
Write-Host "stock upgrade: the app's own update log, last 15 lines"
Get-Content (Join-Path $dir 'data\update.log') -ErrorAction SilentlyContinue | Select-Object -Last 15 | ForEach-Object { Write-Host "  $_" }
"stock upgrade: $prevVersion -> $env:CONTINUUM_VERSION by itself, with its own updater and no state file planted, window back up" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
# The stock launcher's own exit code is not this step's verdict; the assertions above are.
exit 0
