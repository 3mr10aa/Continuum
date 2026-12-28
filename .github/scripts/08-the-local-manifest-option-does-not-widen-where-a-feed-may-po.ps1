$ErrorActionPreference = 'Stop'
pwsh -NoProfile -File .github/scripts/feed-destination-test.ps1
if ($LASTEXITCODE -ne 0) { throw "the feed-destination test failed (exit $LASTEXITCODE)" }
