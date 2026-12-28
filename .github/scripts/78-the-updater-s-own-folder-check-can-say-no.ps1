$ErrorActionPreference = 'Stop'
& (Join-Path (Get-Location).Path '.github/scripts/folder-check-proof.ps1')
if ($LASTEXITCODE -ne 0) { throw "the folder check proof failed (exit $LASTEXITCODE)" }
