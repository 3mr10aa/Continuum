$ErrorActionPreference = 'Stop'
$py = 'package/py/python.exe'
$said = & $py 'engine/scripts/check-runtime-imports.py' --root 'package' --packages $env:CONTINUUM_PKGS --optional 'engine/optional-runtime-imports.txt' --tools 2>&1
$code = $LASTEXITCODE
$lines = @($said | ForEach-Object { "$_" })
$lines | ForEach-Object { Write-Host $_ }
$lines | Where-Object { $_ -like 'OPTIONAL*' } | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($code -ne 0) { throw "the payload imports something it does not carry (exit $code); the name is above" }
"check: every import the payload's code needs resolves inside the payload" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
