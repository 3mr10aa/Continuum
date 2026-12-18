# Closes Continuum before a setup replaces its files, and says whether it did.
#
# The setup runs this itself, from a temporary copy, at the moment it is about to write over
# the program's files. That is why it lives inside the setup and not only in update.ps1: a
# version installed months ago carries its own older updater, and that older updater cannot
# be taught this. The setup that arrives is always the new one, so this is where the closing
# has to be. Windows' Restart Manager cannot close the engine (a console program with no
# window), which is why the setup asks the Restart Manager and then fails; this asks the
# window to close, waits, and only then ends what is left.
#
# Only processes whose executable sits inside the app folder are touched. A python.exe
# installed anywhere else on this machine belongs to the person and is never touched.
#
# Exit: 10 = something was closed, 0 = nothing was running, 2 = something would not close.
param(
  [Parameter(Mandatory = $true)][string]$AppDir,
  [int]$WaitSeconds = 15
)

$ErrorActionPreference = 'Continue'
$root = $AppDir.TrimEnd('\') + '\'
# The setup itself lives in {app}\updates, so "everything under the app folder" would include
# the process doing the closing. The downloaded installers are never the app.
$updates = Join-Path $AppDir 'updates'

function Get-AppProcess {
  $found = @()
  foreach ($proc in @(Get-Process -ErrorAction SilentlyContinue)) {
    if ($proc.Id -eq $PID) { continue }
    $path = $null
    try { $path = $proc.Path } catch { $path = $null }
    if (-not $path) { continue }
    if (-not $path.StartsWith($root, 'OrdinalIgnoreCase')) { continue }
    if ($path.StartsWith($updates, 'OrdinalIgnoreCase')) { continue }
    $found += $proc
  }
  return $found
}

$running = @(Get-AppProcess)
if ($running.Count -eq 0) {
  Write-Output 'close-app: nothing of the app is running'
  exit 0
}

Write-Output ("close-app: {0} process(es) of the app are running: {1}" -f $running.Count, (($running | ForEach-Object { "$($_.ProcessName) ($($_.Id))" }) -join ', '))
foreach ($proc in $running) {
  try { if ($proc.MainWindowHandle -ne 0) { $null = $proc.CloseMainWindow() } } catch { }
}
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline -and @(Get-AppProcess).Count -gt 0) { Start-Sleep -Milliseconds 500 }

foreach ($proc in @(Get-AppProcess)) {
  Write-Output ("close-app: {0} ({1}) did not close by itself, so it is being ended" -f $proc.ProcessName, $proc.Id)
  try { Stop-Process -Id $proc.Id -Force -ErrorAction Stop } catch { Write-Output "close-app: could not end $($proc.Id): $($_.Exception.Message)" }
}
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline -and @(Get-AppProcess).Count -gt 0) { Start-Sleep -Milliseconds 500 }

$left = @(Get-AppProcess)
if ($left.Count -gt 0) {
  Write-Output ("close-app: still running: {0}" -f (($left | ForEach-Object { "$($_.ProcessName) ($($_.Id))" }) -join ', '))
  exit 2
}
Write-Output 'close-app: the app is closed'
exit 10
