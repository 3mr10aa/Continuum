$ErrorActionPreference = 'Stop'
$log = Join-Path $env:LOCALAPPDATA 'Continuum\events.jsonl'
Write-Host "event log: $log"
if (-not (Test-Path $log)) { throw "the app wrote no event log at $log, so the tick log cannot be read" }
$all = @(Get-Content $log -ErrorAction Stop)
$ticksLines = @($all | ForEach-Object { try { $_ | ConvertFrom-Json } catch { $null } } | Where-Object { $_ -and $_.kind -eq 'ticks' })
Write-Host ("event log: {0} line(s), {1} byte(s), {2} tick-log line(s)" -f $all.Count, (Get-Item $log).Length, $ticksLines.Count)
if ($ticksLines.Count -eq 0) { throw "the tick log wrote no line into the app's event log. It is in the binary and did not run" }
foreach ($line in ($ticksLines | Select-Object -Last 10)) {
  Write-Host ("ticks: " + ($line | ConvertTo-Json -Compress))
}
$most = ($ticksLines | Measure-Object -Property ticks -Maximum).Maximum
$worst = ($ticksLines | Measure-Object -Property worst_gap_ms -Maximum).Maximum
$last = $ticksLines[-1]
Write-Host ("ticks: {0} line(s), up to {1} tick(s) in a window, worst gap {2} ms, last at {3} on screen {4}, last gap {5} ms" -f $ticksLines.Count, $most, $worst, $last.ts, $last.screen, $last.since_last_tick_ms)
("ticks: {0} line(s) in the app's event log - up to {1} tick(s) per window, worst gap {2} ms" -f $ticksLines.Count, $most, $worst) | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8

# The other half, measured rather than assumed: with the switch unset nothing may be
# written, because the timer costs a wakeup every 16 ms on a machine that did not ask
# for it.
#
# The order here IS the measurement. This half used to empty the log and then stop the
# window, and a window that was still closing wrote its next one-second line into the
# fresh file - so the step read a line the switch had asked for and called it a line
# the switch did not ask for. That is why it passed in one run and failed in the next
# with the same bytes (run 50815140335: one line). Now: stop first, wait until no
# shell process exists at all, and only then empty the file. No sleep decides it.
$kept = Join-Path $env:RUNNER_TEMP 'events-forced.jsonl'
Copy-Item $log $kept -Force
$deadline = (Get-Date).AddSeconds(30)
Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
$left = @(Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue)
while ($left.Count -gt 0 -and (Get-Date) -lt $deadline) {
  Start-Sleep -Milliseconds 250
  $left = @(Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue)
}
if ($left.Count -gt 0) {
  throw ("a shell process is still alive 30 s after stopping it (pid {0}), so the off case cannot be measured on a quiet log" -f (($left | ForEach-Object { $_.Id }) -join ','))
}
Remove-Item $log -Force -ErrorAction SilentlyContinue
# A line of our own, written when the file is empty and nothing is running. Every line
# after it was written by the window this half is about to start.
Add-Content -Path $log -Value '{"kind":"ci-marker","what":"the log is empty and no shell is running"}' -Encoding utf8
Remove-Item Env:CONTINUUM_FPS_LOG -ErrorAction SilentlyContinue
$vbs = Join-Path $env:LOCALAPPDATA 'Continuum\Continuum.vbs'
if (-not (Test-Path $vbs)) { throw "no $vbs, so the off case cannot be measured" }
$w = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList "`"$vbs`"" -PassThru
Start-Sleep -Seconds 12
$shells = @(Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue)
$stillRunning = $shells.Count
$shellPids = @($shells | ForEach-Object { $_.Id })
# Stop it before reading, so its last line is in the file rather than lost.
$shells | Stop-Process -Force -ErrorAction SilentlyContinue
$deadline = (Get-Date).AddSeconds(30)
$left = @(Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue)
while ($left.Count -gt 0 -and (Get-Date) -lt $deadline) {
  Start-Sleep -Milliseconds 250
  $left = @(Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue)
}
$quiet = 0
$afterMarker = @()
if (Test-Path $log) {
  $seen = $false
  foreach ($row in (Get-Content $log)) {
    $parsed = $null
    try { $parsed = $row | ConvertFrom-Json } catch { $parsed = $null }
    if ($seen) { if ($parsed) { $afterMarker += $parsed } }
    elseif ($parsed -and $parsed.kind -eq 'ci-marker') { $seen = $true }
  }
  $quiet = @($afterMarker | Where-Object { $_.kind -eq 'ticks' }).Count
}
Copy-Item $kept $log -Force
Write-Host ("tick log off: the window came up again ({0} shell process(es) after 12s, pid {1}), and wrote {2} tick-log line(s) after the marker" -f $stillRunning, ($shellPids -join ','), $quiet)
foreach ($row in $afterMarker) {
  Write-Host ("after the marker: " + ($row | ConvertTo-Json -Compress))
}
if ($stillRunning -lt 1) { throw "no shell process appeared with the switch unset, so the off case was not measured - that is not a pass" }
if ($quiet -ne 0) { throw "the tick log wrote $quiet line(s) with CONTINUUM_FPS_LOG unset, so it is always on and every idle window pays for it" }
"ticks: with the switch unset the window came up and wrote no tick-log line, so the timer is off by default" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
# The window the steps below look at is put back, opened the same way, still with
# the switch unset - so the state this step found is the state it leaves.
Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList "`"$vbs`"" | Out-Null
Start-Sleep -Seconds 5
Write-Host ("window back: {0} shell process(es)" -f @(Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue).Count)
