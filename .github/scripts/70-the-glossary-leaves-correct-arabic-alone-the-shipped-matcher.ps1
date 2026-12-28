$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$py = Join-Path $app 'py\python.exe'
$engine = Join-Path $app 'engine'
New-Item -ItemType Directory -Force -Path (Join-Path $engine 'scripts') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $engine 'tests') | Out-Null
Copy-Item 'engine\scripts\run_glossary_guard.py' (Join-Path $engine 'scripts') -Force
Copy-Item 'engine\tests\glossary_guard.json' (Join-Path $engine 'tests') -Force
$env:PYTHONPATH = $engine
$matcher = 'continuum_mcp.terms_correct:apply'
Write-Host "guard: importing the payload's own matcher $matcher from $engine"
$out = & $py (Join-Path $engine 'scripts\run_glossary_guard.py') --matcher $matcher --fixture (Join-Path $engine 'tests\glossary_guard.json') 2>&1 | Out-String
$code = $LASTEXITCODE
Write-Host $out
$out -split "`n" | Where-Object { $_ -match '^NOREPAIR|^DAMAGE|^LATIN|^repaired|^untouched|^matcher=|^ERROR' } | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($code -eq 2) { throw "the glossary guard could not import the shipped matcher (exit 2) and refused to test a stand-in; the ERROR line is above" }
if ($code -ne 0) { throw "the shipped glossary failed one of the two halves - a form it should repair, or a line that had to come back untouched (exit $code); the cases are above" }
