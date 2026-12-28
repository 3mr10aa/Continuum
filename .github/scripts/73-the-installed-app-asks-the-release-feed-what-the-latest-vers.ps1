$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$out = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'update.ps1') -AppDir $dir -Check -Force 2>&1
$code = $LASTEXITCODE
$text = ($out | Out-String)
$out | ForEach-Object { Write-Host $_ }
"update check before publishing exited $code" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
# 0 and 10 are answers: the feed was fetched, its signature verified and the
# versions compared. 2 is an error - acceptable only when there is no feed yet
# (the very first setup release), and never acceptable when the feed exists,
# because an installer whose update check cannot run is exactly what must not ship.
if ($code -eq 0 -or $code -eq 10) { Write-Host "the update check answered (exit $code)"; exit 0 }
if ($text -match '404|Not Found') {
  Write-Host "no published feed yet, which is expected before the first setup release"
  exit 0
}
throw "the installed app cannot check for updates (exit $code). Nothing was published."
