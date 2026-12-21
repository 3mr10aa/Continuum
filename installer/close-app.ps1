# Closes Continuum before a setup replaces its files, and says whether it did.
#
# The setup runs this itself, from a temporary copy, at the moment it is about to write over
# the program's files. That is why it lives inside the setup and not only in update.ps1: a
# version installed months ago carries its own older updater, and that older updater cannot
# be taught this. The setup that arrives is always the new one, so this is where the closing
# has to be.
#
# What it used to miss, and why the app was still running when the files were replaced:
#
#   * it matched on the process's own executable path. The app is started by wscript.exe
#     ({app}\Continuum.vbs) which starts powershell.exe ({app}\launcher.ps1) which starts
#     {app}\shell\continuum-ui.exe. The first two hosts live in System32, so neither was ever
#     selected - and they hold Continuum.vbs and launcher.ps1 open the whole time the app runs,
#     which are two of the files the install deletes.
#   * Process.Path throws for a process of the other bitness. The setup is 32-bit, so the
#     powershell.exe it runs is the SysWOW64 one, and for a 64-bit target that call fails, was
#     caught, and the process was skipped. The script could report "nothing of the app is
#     running" with the whole app running.
#
# So the selection is by WMI: a process belongs to the app when its executable is inside the
# app folder OR its command line names a file inside it. Win32_Process answers for both
# bitnesses and needs no per-process handle.
#
# Only processes that touch the app folder are touched. A python.exe installed anywhere else on
# this machine belongs to the person and is never ended.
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
  # The process that is waiting for this setup is not the app, however much its command line
  # looks like one. update.ps1 re-runs itself from a copy in TEMP when it applies, so the outer
  # run sits there with "-File {app}\update.ps1" on its command line, and the command-line half
  # of the match below selected it and ended it. The update then applied, the copy printed
  # "applied and done, exiting 10", and the app was told -1 - so it would have told the person
  # the update failed. Run 50781586400, step "Prove the update path", is that exact trace.
  # This is the same shape as the setup ending itself, which the /SL5 exclusion below fixes:
  # anything this setup is descended from is waiting for it and is never the app.
  $ancestors = @()
  $cursor = $PID
  for ($i = 0; $i -lt 12; $i++) {
    $me = Get-CimInstance Win32_Process -Filter "ProcessId=$cursor" -ErrorAction SilentlyContinue
    if (-not $me) { break }
    $parent = [int]$me.ParentProcessId
    if ($parent -le 0) { break }
    $ancestors += $parent
    $cursor = $parent
  }
  # What this script saw and what it decided, in a file, because its own output goes into the
  # setup's Exec and is dropped: when a process disappears while the setup runs, the only way to
  # say who ended it is to have written the decision down first.
  $log = Join-Path (Join-Path $AppDir 'data') 'close-app.log'
  try { New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log) | Out-Null } catch { }
  $say = { param($t) try { Add-Content -LiteralPath $log -Value ("{0}  {1}" -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $t) -Encoding utf8 } catch { } }
  & $say ("run: pid {0}, ancestors {1}, app {2}" -f $PID, ($ancestors -join ','), $AppDir)
  foreach ($proc in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
    if ($null -eq $proc) { continue }
    if ($proc.ProcessId -eq $PID) { continue }
    $exe = [string]$proc.ExecutablePath
    $cmd = [string]$proc.CommandLine
    # One ancestor is the exception: the updater that is waiting for this setup. It carries
    # "{app}\update.ps1" on its command line and closing it makes the app report a failure for
    # an update that applied. Every other ancestor is still the app - when the app started the
    # update it is in this chain too - and the app is exactly what has to close, so it is not
    # excepted by being above this process.
    $updaterScript = Join-Path $AppDir 'update.ps1'
    if (($ancestors -contains [int]$proc.ProcessId) -and $cmd -and $cmd.IndexOf($updaterScript, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
      & $say ("skip: {0} ({1}) is the updater waiting for this setup" -f $proc.Name, $proc.ProcessId)
      continue
    }
    if ($exe -and $exe.StartsWith($updates, 'OrdinalIgnoreCase')) { continue }
    # The setup that runs this script is not the app, and it does not look like itself: Inno
    # extracts to a temporary folder and carries the original path in /SL5 on its command line,
    # so the executable is outside {app}\updates while the command line names a file inside it.
    # The command-line half of the match below then found the setup and the setup ended itself -
    # exit -1 to the updater, with the setup's log stopping right after this file was extracted.
    # A downloaded installer is never the app, by its path or by the path in its command line.
    if ($cmd -and $cmd.IndexOf($updates, [StringComparison]::OrdinalIgnoreCase) -ge 0) { continue }
    # The app's own files, by the executable that runs them or by the file the command line
    # names. The second half is what catches wscript.exe holding Continuum.vbs and
    # powershell.exe holding launcher.ps1.
    $byExe = $exe -and $exe.StartsWith($root, 'OrdinalIgnoreCase')
    $byCmd = $cmd -and $cmd.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0
    if (-not ($byExe -or $byCmd)) { continue }
    # Named before it is closed: this is the line that says who ended what.
    & $say ("close: {0} ({1}) exe={2} cmd={3}" -f $proc.Name, $proc.ProcessId, $exe, $cmd)
    $found += $proc
  }
  return $found
}

function Show-Process($proc) {
  $name = if ($proc.Name) { $proc.Name } else { 'process' }
  return "$name ($($proc.ProcessId))"
}

$running = @(Get-AppProcess)
if ($running.Count -eq 0) {
  Write-Output 'close-app: nothing of the app is running'
  exit 0
}

Write-Output ("close-app: {0} process(es) of the app are running: {1}" -f $running.Count, (($running | ForEach-Object { Show-Process $_ }) -join ', '))
foreach ($proc in $running) {
  try {
    $live = Get-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue
    if ($live -and $live.MainWindowHandle -ne 0) { $null = $live.CloseMainWindow() }
  } catch { }
}
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline -and @(Get-AppProcess).Count -gt 0) { Start-Sleep -Milliseconds 500 }

foreach ($proc in @(Get-AppProcess)) {
  Write-Output ("close-app: {0} did not close by itself, so it is being ended" -f (Show-Process $proc))
  try { Stop-Process -Id $proc.ProcessId -Force -ErrorAction Stop } catch { Write-Output "close-app: could not end $($proc.ProcessId): $($_.Exception.Message)" }
}
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline -and @(Get-AppProcess).Count -gt 0) { Start-Sleep -Milliseconds 500 }

$left = @(Get-AppProcess)
if ($left.Count -gt 0) {
  Write-Output ("close-app: still running: {0}" -f (($left | ForEach-Object { Show-Process $_ }) -join ', '))
  exit 2
}
Write-Output 'close-app: the app is closed'
exit 10
