$ErrorActionPreference = 'Stop'
python ci/check_locks.py
if ($LASTEXITCODE -ne 0) { throw "the two locks disagree; the message above names the package and both versions" }
"the two locks agree on what the app offers" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
