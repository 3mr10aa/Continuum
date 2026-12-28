$ErrorActionPreference = 'Stop'
$setup = (Resolve-Path "out/Continuum-Setup-$env:CONTINUUM_VERSION.exe").Path
$log = Join-Path $env:RUNNER_TEMP 'install.log'
$p = Start-Process -FilePath $setup -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/LOG=$log")
if (-not $p.WaitForExit(600000)) { throw 'the installer did not finish within 10 minutes' }
if ($p.ExitCode -ne 0) {
  Get-Content $log -ErrorAction SilentlyContinue | Select-Object -Last 40 | Write-Host
  # 21 is the setup's own payload check, and it writes the file names into this
  # report. The step printed the installer's copy phase and nothing else, so a 21 said
  # "something did not match" and left the reader to guess which file.
  $incomplete = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'install-incomplete.txt'
  if (Test-Path $incomplete) { Write-Host '--- install-incomplete.txt ---'; Get-Content $incomplete | Write-Host }
  throw "the installer exited with $($p.ExitCode)"
}
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
foreach ($rel in @('Continuum.vbs','Continuum.bat','launcher.ps1','update.ps1','version.txt','unins000.exe',
                   'shell\continuum-ui.exe','shell\msvcp140.dll','py\python.exe','py\pythonw.exe',
                   'continuum_mcp\__main__.py','continuum_tokens\__init__.py')) {
  if (-not (Test-Path (Join-Path $dir $rel))) { throw "the installed folder is missing $rel" }
}
# Every payload file must be installed: this is the check that would have caught the
# Excludes bug that dropped continuum_mcp\data\.
# The payload manifest is the definition of the payload: the setup checks itself
# against this same list, so the two checks cannot contradict each other. Counting the
# folder instead made this step fail on conversations\chat.jsonl and conversations\current
# - state the app writes when a proof runs it from package, which the manifest never
# listed and the setup never installed (run 50910334085). A payload file that did not
# install still fails, by name.
$manifest = @(Get-Content 'installer/payload-manifest.txt' | Where-Object { $_ -match '^[0-9a-f]{64}  ' })
if ($manifest.Count -lt 100) { throw "installer/payload-manifest.txt holds $($manifest.Count) entries; that is not the payload" }
$payloadFiles = $manifest.Count
$installedFiles = @(Get-ChildItem $dir -Recurse -File).Count
# The comparison runs every time and it is exact, not a count heuristic: a count can
# match while the sets differ, one file missing and another added, and a count that is
# merely lower does not say which. Every payload file is tested by name.
$missing = @($manifest | ForEach-Object {
  $rel = $_.Substring(66)
  # -LiteralPath, not -Path: Test-Path reads [ and ] as wildcards, so a real payload
  # path such as py\Lib\site-packages\docx\templates\default-docx-template\[Content_Types].xml
  # tests as missing while it sits in the install. That was half of a false failure on
  # 2026-12-15; the installer had compressed the file and put it where it belongs.
  if (-not (Test-Path -LiteralPath (Join-Path $dir $rel))) { $rel }
})
# "present", not "intact": this is Test-Path, which answers whether the path exists. A
# file whose bytes are wrong passes here and is caught by the setup's own hash check,
# so the sentence must not claim more than the check does.
$presence = ("payload files: {0}; installed files: {1}; payload files present by name: {2} of {0}; payload files absent: {3}" -f `
             $payloadFiles, $installedFiles, ($payloadFiles - $missing.Count), $missing.Count)
Write-Host $presence
$presence | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
"presence is Test-Path, not a hash: the setup's own check is what proves the bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($missing.Count -gt 0) {
  Write-Host '--- payload files that did not install ---'
  $missing | Select-Object -First 40 | ForEach-Object { Write-Host "  $_" }
  # The names go in the failure itself, not only in the log above it: an annotation that
  # says "0 files missing" or "a count difference" costs another twenty-minute run.
  $named = ($missing | Select-Object -First 6) -join ', '
  throw ("the installer dropped {0} payload file(s): {1}" -f $missing.Count, $named)
}
foreach ($rel in @('continuum_mcp\data\providers.json')) {
  if (-not (Test-Path -LiteralPath (Join-Path $dir $rel))) { throw "the installed folder is missing $rel, which the engine reads at startup" }
}
$startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Continuum\Continuum.lnk'
$deskDir   = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $deskDir) { $deskDir = Join-Path $env:USERPROFILE 'Desktop' }
$desktop   = Join-Path $deskDir 'Continuum.lnk'
if (-not (Test-Path $startMenu)) { throw "no Start Menu shortcut at $startMenu" }
if (-not (Test-Path $desktop)) { throw "no Desktop shortcut at $desktop" }
$uninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{7F2C41B6-3B9E-4E6A-9E4C-1C0A7E5B2D31}_is1'
if (-not (Test-Path $uninstallKey)) { throw "the app is not in Settings > Apps: $uninstallKey is missing" }
$entry = Get-ItemProperty $uninstallKey
$installed = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
$info = [System.Diagnostics.FileVersionInfo]::GetVersionInfo((Join-Path $dir 'shell\continuum-ui.exe'))
$lines = @(
  "installed to $dir",
  "version.txt says $installed",
  "shell exe FileVersion $($info.FileVersion), ProductName $($info.ProductName)",
  "Programs and Features entry: $($entry.DisplayName) $($entry.DisplayVersion)",
  "Start Menu shortcut: $startMenu",
  "Desktop shortcut: $desktop"
)
$lines | ForEach-Object { Write-Host $_; $_ | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8 }
if ($installed -ne $env:CONTINUUM_VERSION) { throw "the installed version is $installed, the build is $($env:CONTINUUM_VERSION)" }
if ($info.FileVersion -ne $env:CONTINUUM_VERSION) { throw "the installed shell says $($info.FileVersion), the build is $($env:CONTINUUM_VERSION)" }
if ($entry.DisplayVersion -ne $env:CONTINUUM_VERSION) { throw "Programs and Features says $($entry.DisplayVersion), the build is $($env:CONTINUUM_VERSION)" }
