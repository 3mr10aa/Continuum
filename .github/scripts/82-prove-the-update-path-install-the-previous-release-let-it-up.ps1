$ErrorActionPreference = 'Stop'
& (Join-Path (Get-Location).Path '.github/scripts/update-path-proof.ps1')
if ($LASTEXITCODE -ne 0) { throw "the update path proof failed (exit $LASTEXITCODE)" }
