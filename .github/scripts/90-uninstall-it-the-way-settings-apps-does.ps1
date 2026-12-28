$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$unins = Join-Path $dir 'unins000.exe'
if (-not (Test-Path $unins)) { throw "no uninstaller at $unins" }
$p = Start-Process -FilePath $unins -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART')
# Wait for both: the shell goes early, and the uninstaller deletes itself last, a
# moment after the shell is gone. Checking the second too soon is a race, not a defect.
$deadline = (Get-Date).AddSeconds(180)
while (((Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) -or (Test-Path (Join-Path $dir 'unins000.exe'))) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
if (Test-Path (Join-Path $dir 'shell\continuum-ui.exe')) { throw "the uninstaller left the shell behind after 180s" }
if (Test-Path (Join-Path $dir 'unins000.exe')) { throw "the uninstaller left itself behind after 180s" }
$startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Continuum'
$deskDir   = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $deskDir) { $deskDir = Join-Path $env:USERPROFILE 'Desktop' }
$desktop   = Join-Path $deskDir 'Continuum.lnk'
if (Test-Path $desktop) { throw "the uninstaller left the Desktop shortcut behind" }
if (Test-Path $startMenu) {
  $left = Get-ChildItem $startMenu -Recurse -File
  if ($left.Count -gt 0) { throw "the uninstaller left $($left.Count) files in the Start Menu folder" }
}
Write-Host "uninstalled: the shell, the uninstaller, the shortcuts and the Start Menu folder are gone"
"uninstall: clean - no shell, no uninstaller, no shortcuts left" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
