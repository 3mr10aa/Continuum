$ErrorActionPreference = 'Stop'
foreach ($name in @('continuum-offline-python', 'continuum-offline-llama')) {
  $rule = Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue
  if ($rule) { Remove-NetFirewallRule -DisplayName $name; Write-Host "removed $name" } else { Write-Host "no $name to remove" }
}
$left = @(Get-NetFirewallRule -DisplayName 'continuum-offline-*' -ErrorAction SilentlyContinue)
Write-Host ("rules still matching continuum-offline-*: {0}" -f $left.Count)
if ($left.Count -gt 0) { throw "the offline rules are still on this runner: $(($left | ForEach-Object { $_.DisplayName }) -join ', ')" }
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$py = Join-Path $dir 'py\python.exe'
if (-not (Test-Path $py)) { Write-Host 'no installed interpreter on this runner, so there is no network claim to re-check'; exit 0 }
# The same script file the take-away step wrote, run the same way: nothing here
# depends on how an argument with quotes in it survives a process launch.
$probeFile = Join-Path $env:RUNNER_TEMP 'network-probe.py'
if (-not (Test-Path $probeFile)) {
  @'
import socket
socket.create_connection(("1.1.1.1", 443), 5)
print("reached")
'@ | Set-Content -Path $probeFile -Encoding utf8
}
$o = Join-Path $env:RUNNER_TEMP 'probe-back.out'
$e = "$o.err"
$p = Start-Process -FilePath $py -ArgumentList @($probeFile) -Wait -PassThru -RedirectStandardOutput $o -RedirectStandardError $e
$back = ((Get-Content $o -Raw -ErrorAction SilentlyContinue) + " " + (Get-Content $e -Raw -ErrorAction SilentlyContinue)).Trim()
Write-Host ("after the removal, the install's python says: {0}" -f ($back -replace "\s+", " "))
if ($p.ExitCode -ne 0) { throw 'the network did not come back after the rules were removed' }
"offline rules removed and the network is back: the install interpreter reaches 1.1.1.1:443 again" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
