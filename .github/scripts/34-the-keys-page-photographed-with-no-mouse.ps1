$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$exe = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no shell at $exe to photograph" }
$data = Join-Path $env:RUNNER_TEMP 'keys-frame'
New-Item -ItemType Directory -Force -Path $data | Out-Null
$env:CONTINUUM_DATA_DIR            = $data
# The engine writes its session where this says, not where the data folder is: the
# Settings step sets it, and a frame that leaves it out waits for a file that is
# written somewhere else and then says the engine never started.
$env:CONTINUUM_API_SESSION_PATH     = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$p = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app `
  -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'keys-engine.out') `
  -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'keys-engine.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $p.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) { throw "the engine published no session.json for the keys frame" }
Add-Type -AssemblyName System.Windows.Forms
try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } catch { "Set-DisplayResolution did not run: $($_.Exception.Message)" }
Start-Sleep -Seconds 4
python -m pip install pillow
$env:PROTO_SESSION = $session
New-Item -ItemType Directory -Force -Path out | Out-Null
try {
  python .github/scripts/screen7_shot.py (Join-Path $app 'shell\continuum-ui.exe') 4
  if ($LASTEXITCODE -ne 0) { throw "no window was found for the keys page (exit $LASTEXITCODE)" }
  # The popup, which is where a key actually goes, twice: once with no stored key and
  # once with one, so the fingerprint and the delete control have something to draw.
  # The fixture key is a made-up value and it goes into this step's own temporary
  # store, which is deleted with the runner - nothing of the build machine ships.
  $pop = Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'screen4-window.png' | Sort-Object LastWriteTime | Select-Object -Last 1
  if ($pop) { Copy-Item $pop.FullName (Join-Path $env:RUNNER_TEMP 'keys-closed.png') -Force }
  $env:PROTO_KEYS_POPUP = 'aimlapi'
  python .github/scripts/screen7_shot.py (Join-Path $app 'shell\continuum-ui.exe') 4
  if ($LASTEXITCODE -ne 0) { throw "no window was found for the keys popup (exit $LASTEXITCODE)" }
  $open = Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'screen4-window.png' | Sort-Object LastWriteTime | Select-Object -Last 1
  if ($open) { Copy-Item $open.FullName (Join-Path $env:RUNNER_TEMP 'keys-popup-empty.png') -Force }
  # The key is stored through the engine's own route with the session's token, before
  # the shell starts, so the row it loads already knows the provider has one. Doing it
  # from the app at startup raced the session file and stored nothing.
  $sessionJson = Get-Content $session -Raw | ConvertFrom-Json
  $token = $sessionJson.token
  if (-not $token) { $token = $sessionJson.api_token }
  $endpoint = "http://127.0.0.1:$($sessionJson.port)"
  $body = @{ key = 'fixture-not-a-real-key-0000' } | ConvertTo-Json
  Invoke-RestMethod -Uri "$endpoint/v1/providers/aimlapi/key" -Method Post -Body $body `
    -ContentType 'application/json' -Headers @{ Authorization = "Bearer $token" } | Out-Null
  Write-Host "keys fixture: a key was stored for aimlapi through the engine"
  python .github/scripts/screen7_shot.py (Join-Path $app 'shell\continuum-ui.exe') 4
  if ($LASTEXITCODE -ne 0) { throw "no window was found for the keys popup with a key (exit $LASTEXITCODE)" }
  $withkey = Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'screen4-window.png' | Sort-Object LastWriteTime | Select-Object -Last 1
  if ($withkey) { Copy-Item $withkey.FullName (Join-Path $env:RUNNER_TEMP 'keys-popup-key.png') -Force }
  Remove-Item Env:PROTO_KEYS_POPUP -ErrorAction SilentlyContinue
  Remove-Item Env:PROTO_KEYS_KEY -ErrorAction SilentlyContinue
  # The saved tab, with the key that is now stored: the view a person reaches from the
  # switch, on the page itself rather than in the popup.
  $env:PROTO_KEYS_SAVED = '1'
  python .github/scripts/screen7_shot.py (Join-Path $app 'shell\continuum-ui.exe') 4
  if ($LASTEXITCODE -ne 0) { throw "no window was found for the saved keys view (exit $LASTEXITCODE)" }
  $savedShot = Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'screen4-window.png' | Sort-Object LastWriteTime | Select-Object -Last 1
  if ($savedShot) { Copy-Item $savedShot.FullName (Join-Path $env:RUNNER_TEMP 'keys-saved.png') -Force }
  Remove-Item Env:PROTO_KEYS_SAVED -ErrorAction SilentlyContinue
  # The press frame: the provider card's own callback, called from the environment with
  # the same argument its TouchArea passes, and the app prints what the press filled -
  # the popup id, the mark's width, the letter and the site - so the frame and the line
  # are the same state. A harness cannot put a finger on the screen; this is the
  # closest honest step, and it is the callback rather than a physical press.
  $env:PROTO_KEYS_POP = 'aimlapi'
  python .github/scripts/screen7_shot.py (Join-Path $app 'shell\continuum-ui.exe') 4
  if ($LASTEXITCODE -ne 0) { throw "no window was found for the provider card's press (exit $LASTEXITCODE)" }
  $pressShot = Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'screen4-window.png' | Sort-Object LastWriteTime | Select-Object -Last 1
  if ($pressShot) { Copy-Item $pressShot.FullName (Join-Path $env:RUNNER_TEMP 'keys-press.png') -Force }
  Remove-Item Env:PROTO_KEYS_POP -ErrorAction SilentlyContinue
} finally {
  if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
  Remove-Item $session -Force -ErrorAction SilentlyContinue
}
foreach ($extra in 'keys-closed','keys-popup-empty','keys-popup-key','keys-saved','keys-press') {
  $f = Join-Path $env:RUNNER_TEMP ($extra + '.png')
  if (Test-Path $f) { Copy-Item $f (Join-Path 'out' ($extra + '.png')) -Force; "shot: $extra $((Get-Item $f).Length) bytes" }
}
$shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'screen4-*.png' | Sort-Object LastWriteTime)
if ($shots.Count -eq 0) { throw 'no picture of the keys page was written' }
foreach ($s in $shots) {
  if ($s.Length -lt 20000) { throw ("{0} is only {1} bytes, which is a blank frame rather than a page" -f $s.Name, $s.Length) }
  $name = 'keys-' + $s.Name
  Copy-Item $s.FullName (Join-Path 'out' $name) -Force
  Write-Host ("shot: {0} {1} bytes" -f $name, $s.Length)
  "shot: $name $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
