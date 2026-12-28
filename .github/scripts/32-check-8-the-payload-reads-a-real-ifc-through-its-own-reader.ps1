$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$py = Join-Path $app 'py\python.exe'
New-Item -ItemType Directory -Force -Path (Join-Path $app 'engine\scripts') | Out-Null
Copy-Item 'engine\scripts\ifc_roundtrip.py' (Join-Path $app 'engine\scripts') -Force
$out = & $py (Join-Path $app 'engine\scripts\ifc_roundtrip.py') 2>&1 | Out-String
$code = $LASTEXITCODE
Write-Host $out
if ($code -ne 0) { throw "the payload could not read an IFC it exported itself (exit $code); the reason is above" }
$out -split "`n" | Where-Object { $_ -match '^(ifc|source|elements|wall|coverage|the payload reads)' } | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
