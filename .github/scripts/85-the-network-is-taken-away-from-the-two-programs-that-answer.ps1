$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$py = Join-Path $dir 'py\python.exe'
$llama = Join-Path $dir 'llama\b13269\llama-server.exe'
foreach ($f in @($py, $llama)) { if (-not (Test-Path $f)) { throw "no $f to block, so the offline proof cannot be set up" } }

# Before: the same interpreter does reach out, so a failure below is the rule and not
# a network that was down anyway.
# A probe whose failure is the point: its stderr is expected, so it is written to a
# file and read back rather than piped. PowerShell 7 turns a native command's stderr
# into a terminating error under ErrorActionPreference Stop, and the first run of this
# step went red on the very output it was waiting for.
# A file, not a -c one-liner: Start-Process joins its arguments without quoting, so
# the probe arrived with its quotes gone and Python answered SyntaxError without ever
# touching the network - which then read as "the runner cannot reach the network".
# A script file has nothing to quote.
$probeFile = Join-Path $env:RUNNER_TEMP 'network-probe.py'
@'
import socket
socket.create_connection(("1.1.1.1", 443), 5)
print("reached")
'@ | Set-Content -Path $probeFile -Encoding utf8
function Invoke-Probe($exe, $script) {
  $o = Join-Path $env:RUNNER_TEMP ("probe-{0}.out" -f [guid]::NewGuid().ToString('N'))
  $e = "$o.err"
  $p = Start-Process -FilePath $exe -ArgumentList @($script) -Wait -PassThru -RedirectStandardOutput $o -RedirectStandardError $e
  $said = ((Get-Content $o -Raw -ErrorAction SilentlyContinue) + " " + (Get-Content $e -Raw -ErrorAction SilentlyContinue)).Trim()
  return [pscustomobject]@{ code = $p.ExitCode; said = ($said -replace "\s+", " ") }
}
$before = Invoke-Probe $py $probeFile
Write-Host ("before the rule, the install's python says: {0}" -f $before.said)
if ($before.code -ne 0) { throw 'the install interpreter cannot reach the network even before the rule, so this run cannot tell a block from an outage' }

# After: blocked by program. Nothing else on this machine is touched.
New-NetFirewallRule -DisplayName 'continuum-offline-python' -Direction Outbound -Action Block -Program $py -Profile Any | Out-Null
New-NetFirewallRule -DisplayName 'continuum-offline-llama' -Direction Outbound -Action Block -Program $llama -Profile Any | Out-Null
foreach ($name in @('continuum-offline-python', 'continuum-offline-llama')) {
  $rule = Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue
  if (-not $rule -or $rule.Enabled -ne 'True') { throw "the rule $name is not in force" }
  Write-Host ("rule in force: {0} -> {1}, enabled {2}" -f $name, $rule.Action, $rule.Enabled)
}
$after = Invoke-Probe $py $probeFile
Write-Host ("after the rule, the same interpreter says: {0}" -f $after.said)
if ($after.code -eq 0) { throw 'the block did not take: the install interpreter still reached 1.1.1.1:443, so the next step would prove nothing about being offline' }
"the network was taken away from {0} and {1} by program, and the same interpreter that reached 1.1.1.1:443 before cannot reach it now" -f $py, $llama | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
