$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$data = Join-Path $app 'data'
$env:CONTINUUM_DATA_DIR             = $data
$env:CONTINUUM_API_SESSION_PATH     = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
# Hidden and redirected, exactly as launcher.ps1 starts it for a person. Started
# plainly, python.exe is a console program and leaves a console window on the
# desktop printing engine JSON - which then sits in the picture and makes the
# frame look like the app opened one. The 87bc4a8 and ddc2487 desktop frames
# both carry that window, and it is this line that put it there.
$p = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app `
  -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'frame-engine.out') `
  -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'frame-engine.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $p.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) { throw "the engine published no session.json for the frame" }
# 1920x1080, the size of the machines this is for; the runner starts at 1024x768,
# which is not a screen anybody has.
Add-Type -AssemblyName System.Windows.Forms
try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } catch { "Set-DisplayResolution did not run: $($_.Exception.Message)" }
Start-Sleep -Seconds 4
python -m pip install pillow
$env:PROTO_SESSION = $session
New-Item -ItemType Directory -Force -Path out | Out-Null
try {
  python .github/scripts/screen7_shot.py (Join-Path $app 'shell\continuum-ui.exe')
} finally {
  if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
  # A session file outlives the engine that wrote it, and the next check trusts
  # one that exists. Leaving it here made CHECK 3 and 4 read a dead endpoint and
  # fail on "actively refused" - a leftover from this step, not a broken app.
  Remove-Item $session -Force -ErrorAction SilentlyContinue
}
$shots = Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter "settings-*.png" | Sort-Object LastWriteTime
if (-not $shots) { throw "no picture was written" }
$shots | ForEach-Object { Copy-Item $_.FullName (Join-Path 'out' $_.Name) -Force; "shot: $($_.Name) $($_.Length) bytes" }
