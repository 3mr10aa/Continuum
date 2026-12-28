$ErrorActionPreference = 'Stop'
foreach ($f in @('package/update.ps1','package/launcher.ps1','installer/close-app.ps1','.github/scripts/folder-check-proof.ps1','.github/scripts/update-path-proof.ps1','.github/scripts/handback-outer.ps1','.github/scripts/handback-child.ps1','.github/scripts/feed-destination-test.ps1')) {
  $errors = $null
  [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f).Path, [ref]$null, [ref]$errors) | Out-Null
  if ($errors.Count -gt 0) {
    $errors | ForEach-Object { Write-Host "$f $($_.Extent.StartLineNumber): $($_.Message)" }
    throw "$f does not parse"
  }
  Write-Host "$f parses"
}
# The parser that matters is the one on the person's machine: Windows PowerShell 5.1,
# not this runner's pwsh 7. A script that parses here can still fail there - 5.1 reads
# a file with no byte-order mark as ANSI, so any non-ASCII text in it breaks the
# parse, and that is a broken update on a machine with no developer tools.
$probe = @'
foreach ($f in @('package/update.ps1','package/launcher.ps1','installer/close-app.ps1','.github/scripts/folder-check-proof.ps1','.github/scripts/update-path-proof.ps1','.github/scripts/handback-outer.ps1','.github/scripts/handback-child.ps1','.github/scripts/feed-destination-test.ps1')) {
  $errors = $null
  [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f).Path, [ref]$null, [ref]$errors) | Out-Null
  if ($errors.Count -gt 0) {
    $errors | ForEach-Object { Write-Host "$f $($_.Extent.StartLineNumber): $($_.Message)" }
    exit 1
  }
  Write-Host "$f parses under Windows PowerShell 5.1"
}
exit 0
'@
$probePath = Join-Path $env:RUNNER_TEMP 'parse51.ps1'
[System.IO.File]::WriteAllText($probePath, $probe, [System.Text.UTF8Encoding]::new($false))
& (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe') -NoProfile -ExecutionPolicy Bypass -File $probePath
if ($LASTEXITCODE -ne 0) { throw "a shipped script does not parse under Windows PowerShell 5.1, which is what a person's machine has" }
