$ErrorActionPreference = 'Stop'
# This runs the bytes that are about to be packed: package\voice\whisper-cli.exe
# against the packaged model, whatever its versioned filename says. Nothing is fetched here.
# A dependency missing from package\voice shows up as this check failing, before
# the installer is built rather than on Amr's machine.
$app = (Resolve-Path 'package').Path
$cli = Join-Path $app 'voice\whisper-cli.exe'
$model = Join-Path $app "models\$env:VOICE_MODEL_FILE"
foreach ($f in @($cli, $model)) { if (-not (Test-Path $f)) { throw "the payload has no $f" } }
$clip = Join-Path $env:RUNNER_TEMP 'jfk.wav'
$env:CONTINUUM_PY = Join-Path $app 'py\python.exe'
New-Item -ItemType Directory -Force -Path (Join-Path $app 'engine\scripts') | Out-Null
Copy-Item 'engine\scripts\voice_smoke.py' (Join-Path $app 'engine\scripts') -Force
Push-Location (Join-Path $app 'engine')
try {
  $out = (& python 'scripts\voice_smoke.py' $model $clip 'ask not what your country can do for you' $cli 2>&1 | Out-String)
} finally { Pop-Location }
Write-Host $out
if ($LASTEXITCODE -ne 0 -or $out -notmatch 'VOICE OK') {
  throw "the packaged runner and model did not transcribe the clip: $out"
}
"CHECK 7: the packaged whisper-cli.exe and the packaged model transcribed a real clip through the engine" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
