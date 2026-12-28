$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$out = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'update.ps1') -AppDir $dir -Check -Force 2>&1
$code = $LASTEXITCODE
$out | ForEach-Object { Write-Host $_ }
$out | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($code -ne 0) { throw "the update check against the published feed exited $code, expected 0 (up to date at $env:CONTINUUM_VERSION)" }
exit 0
