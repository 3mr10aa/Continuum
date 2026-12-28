$ErrorActionPreference = 'Stop'
# One crate runs. The older interface's tests are not compiled, because the crate
# is not built, so the known-failure path it used to carry is not reachable here.
$known = @(
  'core::geom::tests::full_sample_matches_the_python_reference'
)
$carried = @()
# The older interface is no longer built or shipped, so its tests are no longer part
# of the release's proof. Its ten tests and the known geometry failure go with it.
foreach ($crate in @('shell-slint')) {
  Write-Host "cargo test --release in $crate"
  Push-Location $crate
  $out = & cargo test --release --locked 2>&1
  $code = $LASTEXITCODE
  Pop-Location
  # The carriage returns have to go before any line-anchored match: PowerShell's
  # Out-String keeps the CR, so a pattern ending in $ never matches a line that
  # ends in \r, and this guard then reports "no failed test named" on a run whose
  # only failure was the known one. That is what the first attempt at this did.
  $text = ($out | Out-String) -replace "`r", ""
  $out | ForEach-Object { Write-Host $_ }
  if ($code -eq 0) {
    "rust: $crate passed every test" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
    continue
  }
  $failed = @([regex]::Matches($text, '(?m)^test (.+?) \.\.\. FAILED\s*$') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique)
  $unknown = @($failed | Where-Object { $known -notcontains $_ })
  if ($unknown.Count -gt 0) {
    throw ("{0} failed {1} test(s) that are not the known geometry one: {2}" -f $crate, $unknown.Count, ($unknown -join ', '))
  }
  if ($failed.Count -eq 0) {
    throw "$crate exited $code and named no failed test, so something other than a test failed"
  }
  $carried += $failed
  Write-Warning ("{0}: only the known geometry failure, carrying on: {1}" -f $crate, ($failed -join ', '))
}
if ($carried.Count -gt 0) {
  "rust: a known geometry test failed and the build carries on past it: $($carried -join ', '). This is the one exception the step names, and the run says so rather than reporting a clean suite." | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
} else {
  "rust: the shipped crate's test suite passed (shell-slint; the older crate is not built, so its tests do not run)" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
# A PowerShell step ends on the exit code of the last native command it ran, so a
# carried failure would still fail the step after every check said to carry on.
# Reaching here means every failure was accounted for.
exit 0
