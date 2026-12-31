$ErrorActionPreference = 'Stop'
# The negative control for the gate counter.
#
# Every run that reports "gate failures: 0" is also consistent with a gate that counts nothing or
# has stopped running, and the run of 52928922510 showed exactly that hole: nine zeroes and not
# one line anywhere in the log to prove the counter would ever have said anything else.
#
# So the app is handed a gate failure on purpose (CONTINUUM_GATE_SELFTEST) and asked to end on its
# own (PROTO_EXIT_AFTER_MS, so the count and the exit code are the process's own). Twice: once
# without CONTINUUM_GATE_STRICT, where it must still print the count and exit zero, and once with
# it, where the count must be the exit code - 3.
$built = (Resolve-Path "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe").Path
if (-not (Test-Path $built)) { throw "no shell at $built" }

function Invoke-Gate([bool]$strict) {
  $env:CONTINUUM_GATE_SELFTEST = '1'
  $env:PROTO_EXIT_AFTER_MS = '2500'
  if ($strict) { $env:CONTINUUM_GATE_STRICT = '1' }
  else { Remove-Item Env:CONTINUUM_GATE_STRICT -ErrorAction SilentlyContinue }
  # The app is a windows-subsystem binary, so `& $app` returns at once and `$LASTEXITCODE` stays
  # empty: the first version of this step printed "exit=" and threw on a run that had done nothing
  # wrong, and every step after it was skipped. Start-Process -Wait is what waits for a windowed
  # process, and the exit code is the process's own.
  $out = Join-Path $env:RUNNER_TEMP ("gate-selftest-{0}.out.log" -f ([guid]::NewGuid().ToString('N')))
  $err = "$out.err"
  $proc = Start-Process -FilePath $built -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
  if (-not $proc.WaitForExit(60000)) {
    try { $proc.Kill() } catch { }
    throw "the app did not end within 60s although PROTO_EXIT_AFTER_MS=2500, so its count and exit code cannot be read"
  }
  $code = $proc.ExitCode
  $stdout = if (Test-Path $out) { (Get-Content $out -Raw) -replace "`r", "" } else { "" }
  $stderr = if (Test-Path $err) { (Get-Content $err -Raw) -replace "`r", "" } else { "" }
  $text = $stdout + "`n" + $stderr
  Write-Host ("gate selftest strict={0} exit={1}" -f $strict, $code)
  foreach ($line in ($text -split "`n" | Where-Object { $_ -match 'gate failures:|GATE STRICT|GATE FAIL:' })) {
    Write-Host ("  " + $line.Trim())
  }
  return @{ Code = $code; Text = $text }
}

$plain = Invoke-Gate $false
# The line that was counted has to be the gate's own refusal, in the gate's own words: a counter
# that prints a sentence it was handed proves the counter, and this control exists because a gate
# can stop refusing while the counter goes on saying zero.
if ($plain.Text -notmatch 'GATE FAIL: رقم في سطر عربي من غير عزل:') {
  throw "the display gate did not refuse the bare number this control hands it, so the count below says nothing about the gate"
}
if ($plain.Text -notmatch '(?m)^gate failures: 1\s*$') {
  throw "the app was handed one gate failure and did not print 'gate failures: 1'"
}
if ($plain.Code -ne 0) {
  throw ("without CONTINUUM_GATE_STRICT the app must still exit zero; it exited {0}" -f $plain.Code)
}

$strict = Invoke-Gate $true
if ($strict.Text -notmatch '(?m)^gate failures: 1\s*$') {
  throw "the strict run did not print 'gate failures: 1'"
}
if ($strict.Code -ne 3) {
  throw ("CONTINUUM_GATE_STRICT with one failure must exit 3; it exited {0}" -f $strict.Code)
}

Remove-Item Env:CONTINUUM_GATE_SELFTEST, Env:CONTINUUM_GATE_STRICT, Env:PROTO_EXIT_AFTER_MS -ErrorAction SilentlyContinue
Write-Host "the gate counts a failure it was handed, prints it, and strict makes it the exit code: 1 -> 3"
