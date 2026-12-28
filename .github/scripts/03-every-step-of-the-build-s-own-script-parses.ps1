$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:RUNNER_TEMP 'steps'
Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue
python .github/scripts/steps_parse.py .github/workflows/build-windows.yml $dir
if ($LASTEXITCODE -ne 0) { throw 'the steps of the build could not be pulled out of the workflow' }
$bad = 0
foreach ($f in @(Get-ChildItem $dir -Filter *.ps1 | Sort-Object Name)) {
  $errors = $null
  [System.Management.Automation.Language.Parser]::ParseFile($f.FullName, [ref]$null, [ref]$errors) | Out-Null
  if ($errors.Count -gt 0) {
    $bad++
    $errors | Select-Object -First 6 | ForEach-Object { Write-Host "$($f.Name) line $($_.Extent.StartLineNumber): $($_.Message)" }
  }
}
Write-Host ("step scripts parsed: {0}, with errors: {1}" -f @(Get-ChildItem $dir -Filter *.ps1).Count, $bad)
if ($bad -gt 0) { throw "$bad step script(s) of the build do not parse, so those steps would never run" }
