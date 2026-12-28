$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$exe = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no shell at $exe to photograph" }
# The data folder, set the way the Settings step sets it. Each run: step is its own
# PowerShell process, so nothing carries over from an earlier step, and with neither
# this nor PROTO_SESSION set the app has no journal path to write to and the page
# cannot record the open the frame exists to prove.
$data = Join-Path $app 'data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
$env:CONTINUUM_DATA_DIR         = $data
$env:CONTINUUM_API_SESSION_PATH = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR    = Join-Path $data 'secrets'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
# The engine, because an open is not a local read: the drawing goes through the
# engine's own reader. Without it the app logs 'no session at ""' and the open
# never happens, which is exactly what the journal check then reports as zero rows.
# Hidden and redirected, as launcher.ps1 starts it for a person.
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$engine = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app `
  -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'core-frame-engine.out') `
  -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'core-frame-engine.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $engine.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) { throw "the engine published no session.json, so no drawing can be opened through it" }
$env:PROTO_SESSION = $session
Add-Type -AssemblyName System.Windows.Forms
try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } catch { "Set-DisplayResolution did not run: $($_.Exception.Message)" }
Start-Sleep -Seconds 3
python -m pip install --quiet pillow
if ($LASTEXITCODE -ne 0) { throw "pillow did not install" }
# The model, the element names and the demo's own label are Arabic.
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$started = Get-Date
foreach ($view in @('plan','3d','clock')) {
  Write-Host "photographing the $view view"
  python .github/scripts/core_shot.py $exe $view
  if ($LASTEXITCODE -ne 0) { throw "the $view frame was not produced (exit $LASTEXITCODE)" }
}
# The frame that proves an open: the sample plan through PROTO_CORE_PATH, which is
# the same function the file dialog's answer ends in, with the details layer on so
# the journal and the frame counter are in the picture. The script fails when the
# journal has no row, because a journal that draws empty is the defect this exists
# to catch rather than a picture to collect.
$plan = (Resolve-Path 'engine/continuum_mcp/programs/autodesk/examples/sample_plan.dxf').Path
Write-Host "opening the sample plan through the engine: $plan"
python .github/scripts/core_shot.py $exe plan $plan
if ($LASTEXITCODE -ne 0) { throw "the sample plan frame was not produced, or the journal it wrote has no row (exit $LASTEXITCODE)" }
"core: the sample plan opened through PROTO_CORE_PATH and the journal has a row" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if (-not $engine.HasExited) { Stop-Process -Id $engine.Id -Force }
Remove-Item $session -Force -ErrorAction SilentlyContinue
$shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'core-*.png' | Where-Object { $_.LastWriteTime -gt $started.AddMinutes(-2) } | Sort-Object LastWriteTime)
if ($shots.Count -eq 0) { throw 'no Core picture was written' }
foreach ($s in $shots) {
  if ($s.Length -lt 20000) { throw ("{0} is only {1} bytes, which is a blank or near-blank frame rather than a screen" -f $s.Name, $s.Length) }
  Copy-Item $s.FullName (Join-Path 'out' $s.Name) -Force
  Write-Host ("shot: {0} {1} bytes" -f $s.Name, $s.Length)
  "shot: $($s.Name) $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
