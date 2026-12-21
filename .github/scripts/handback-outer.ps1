# A stand-in for the first run of update.ps1: the one that re-runs itself from a copy in TEMP and
# hands the copy's exit code back to whoever called it. Nothing else happens here - the question
# is only whether 10 survives the hand-back.
$ErrorActionPreference = 'Stop'
$winps = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$child = Join-Path $PSScriptRoot 'handback-child.ps1'
& $winps -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $child
$code = $LASTEXITCODE
Write-Host "hand-back outer: the child returned $code"
exit $code
