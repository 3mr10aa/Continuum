$ErrorActionPreference = 'Stop'
$exe = (Resolve-Path "out/Continuum-Setup-$env:CONTINUUM_VERSION.exe").Path
$dir = Join-Path $env:RUNNER_TEMP 'tamper'
if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
$log = Join-Path $env:RUNNER_TEMP 'tamper-1.log'
$p = Start-Process -FilePath $exe -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/DIR=$dir","/LOG=$log")
if (-not $p.WaitForExit(900000)) { throw 'the first install into the tamper folder did not finish' }
if ($p.ExitCode -ne 0) {
  foreach ($line in @(Get-Content $log -Tail 30 -ErrorAction SilentlyContinue)) { Write-Host $line }
  throw "a clean install into $dir exited $($p.ExitCode)"
}
if (-not (Test-Path (Join-Path $dir 'install-complete.txt'))) { throw 'a clean install wrote no sentinel' }
Write-Host 'tamper: a clean install into a fresh folder is stamped finished'

$model = Join-Path $dir ("models\" + $env:VOICE_MODEL_FILE)
if (-not (Test-Path $model)) { throw "the model $env:VOICE_MODEL_FILE is not in the installed folder" }
Add-Content -Path $model -Value 'x' -NoNewline
$tamperedHash = (Get-FileHash $model -Algorithm SHA256).Hash.ToLower()
$said = "tamper: {0} now hashes to {1}, and the manifest names another" -f $env:VOICE_MODEL_FILE, $tamperedHash
Write-Host $said
$said | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8

$log2 = Join-Path $env:RUNNER_TEMP 'tamper-2.log'
$p2 = Start-Process -FilePath $exe -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/DIR=$dir","/LOG=$log2")
if (-not $p2.WaitForExit(900000)) { throw 'the second install into the tamper folder did not finish' }
Write-Host "tamper: the second install exited $($p2.ExitCode)"
if ($p2.ExitCode -ne 21) {
  foreach ($line in @(Get-Content $log2 -Tail 30 -ErrorAction SilentlyContinue)) { Write-Host $line }
  throw "the setup exited $($p2.ExitCode) over a folder that does not match what it packed; 21 is the code that says it checked"
}
$sentinel = Join-Path $dir 'install-complete.txt'
$stamped = Test-Path $sentinel
if ($stamped) { throw 'the setup stamped an install it knew was not what it packed' }
# Where the 21 came from, in words a reader can check: this script never returns 21 -
# it either continues or throws, and a throw exits 1. So a 21 in $p2.ExitCode is the
# setup's own guard, not this step's.
$reason = Join-Path $dir 'install-incomplete.txt'
$why = if (Test-Path $reason) { ((Get-Content $reason -Raw) -replace "`r?`n", ' ').Trim() } else { 'MISSING' }
$tamper = @(
  "tamper: the setup exited $($p2.ExitCode) over a folder that does not match what it packed",
  "tamper: install-complete.txt after the tampered install: absent",
  "tamper: install-incomplete.txt after the tampered install: $why",
  "tamper: the code came from the setup - this step never returns 21; it throws, and a throw is exit 1",
  "tamper: so the payload hash check refused the folder and wrote no sentinel"
)
$tamper | ForEach-Object { Write-Host $_; $_ | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8 }
