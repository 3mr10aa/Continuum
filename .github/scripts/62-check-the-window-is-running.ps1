$ErrorActionPreference = 'Stop'
$facts = Get-Content (Join-Path $env:RUNNER_TEMP 'launch.json') -Raw | ConvertFrom-Json
Write-Host ("shell processes: {0} ({1}); waited {2:N1}s" -f $facts.shell, ($facts.shells -join ', '), $facts.waited)
if ($facts.shell -lt 1) {
  $dir = Join-Path $env:LOCALAPPDATA 'Continuum'
  Write-Host '--- what the launcher and the engine left behind ---'
  foreach ($f in @('data\engine.out.log','data\engine.err.log','data\update-check.log','data\update-apply.log')) {
    $lp = Join-Path $dir $f
    if (Test-Path $lp) { Write-Host "--- ${f} ---"; Get-Content $lp -Tail 40 | Write-Host }
    else { Write-Host "--- ${f}: not written ---" }
  }
  Write-Host ("session.json present: {0}" -f (Test-Path (Join-Path $dir 'data\session.json')))
  Get-Process -Name 'python','pythonw','wscript','powershell' -ErrorAction SilentlyContinue |
    Select-Object Id,ProcessName,StartTime | Format-Table | Out-String | Write-Host
  throw ("the window did not open: no shell process after {0:N1}s" -f $facts.waited)
}
# A process is not a window. A shell can be running with nothing a person could see,
# which is the difference between "the shortcut started something" and "a window
# opened", and it is the second one Amr will judge. The handle is the assertion.
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$shellProc = $null
$winDeadline = (Get-Date).AddSeconds(45)
while ((Get-Date) -lt $winDeadline) {
  $shellProc = Get-Process -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith($dir) -and $_.ProcessName -like 'continuum-*' } |
    Select-Object -First 1
  if ($shellProc) { $shellProc.Refresh(); if ($shellProc.MainWindowHandle -ne 0) { break } }
  Start-Sleep -Seconds 2
}
if (-not $shellProc) { throw 'no shell process from the install folder is running, so there is no window to find' }
$shellProc.Refresh()
Write-Host ("window: pid {0} {1}, handle {2}, title '{3}', responding {4}" -f $shellProc.Id, $shellProc.ProcessName, $shellProc.MainWindowHandle, $shellProc.MainWindowTitle, $shellProc.Responding)
if ($shellProc.MainWindowHandle -eq 0) {
  throw ("the shell process {0} is running but owns no visible window after 45s, so a person would see nothing" -f $shellProc.Id)
}
if (-not $shellProc.Responding) { throw "the window is up but the process is not responding, which is a frozen window a person would have to kill" }
"CHECK window: the shortcut opened a visible window, pid $($shellProc.Id), title '$($shellProc.MainWindowTitle)'" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
