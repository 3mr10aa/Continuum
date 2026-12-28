$ErrorActionPreference = 'Stop'
$winps = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$outer = Join-Path (Get-Location).Path '.github/scripts/handback-outer.ps1'
& $winps -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $outer
$code = $LASTEXITCODE
Write-Host "hand-back: a child that exits 10 reached the caller as $code"
if ($code -ne 10) { throw "a child that exits 10 came back as $code, so the updater's own result is lost on the way to the app" }
"hand-back: a child that exits 10 reaches the caller as 10 through two Windows PowerShell runs" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8; $global:LASTEXITCODE = 0
