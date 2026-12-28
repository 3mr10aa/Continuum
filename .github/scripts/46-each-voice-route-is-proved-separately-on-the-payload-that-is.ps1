$ErrorActionPreference = 'Stop'
# Three engines, three routes, and one green line over all of them would be the mel
# gate again. This asserts the routing and then makes each engine transcribe: Arabic
# to Metro against the reference text character for character, English to tiny.en
# against the sentence in the clip, and the detector's two decisions - English on a
# real English clip, and never English on an Arabic one.
$app = (Resolve-Path 'package').Path
$env:CONTINUUM_PY = Join-Path $app 'py\python.exe'
# The script prints the Arabic transcript it asserts, and Windows hands a process the
# ANSI code page on stdout by default.
$env:PYTHONIOENCODING = 'utf-8'
New-Item -ItemType Directory -Force -Path (Join-Path $app 'engine\scripts') | Out-Null
Copy-Item 'engine\scripts\voice_routes.py' (Join-Path $app 'engine\scripts') -Force
Push-Location (Join-Path $app 'engine')
try {
  # The payload's own interpreter, not the runner's: this imports the engine, and the
  # engine's dependencies are in package\py. The runner's python has no pydantic, and
  # that is a one-second failure that looks like a broken route.
  if (-not (Test-Path $env:CONTINUUM_PY)) { throw "the payload has no interpreter at $env:CONTINUUM_PY" }
  $out = (& $env:CONTINUUM_PY 'scripts\voice_routes.py' $app (Join-Path $app '..\native\metro\references') (Join-Path $env:RUNNER_TEMP 'jfk.wav') 2>&1 | Out-String)
  $code = $LASTEXITCODE
} finally { Pop-Location }
Write-Host $out
if ($code -ne 0 -or $out -notmatch 'ROUTES OK') { throw "a voice route did not hold: $out" }
($out -split "`n" | Where-Object { $_ -match '^route ' }) | ForEach-Object {
  Write-Host $_; $_ | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
"routes: arabic to Metro, english to tiny.en, the detector on both sides - each proved on its own line" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
