$ErrorActionPreference = 'Stop'
# Step 13 photographs the app in the payload, before an installer exists. This one
# photographs the app the installer put on disk, from the install folder's own binary
# and its own engine, because the window a person sees is the installed one. It sits
# before the publish step, so a broken screenshot cannot leave a release behind it.
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$data = Join-Path $dir 'data'
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$env:CONTINUUM_DATA_DIR             = $data
$env:CONTINUUM_API_SESSION_PATH     = $session
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
# Hidden and redirected, as launcher.ps1 does it for a person: a plainly started
# python.exe is a console program and leaves its console on the desktop, inside
# the picture, looking like the app opened it.
$p = Start-Process -FilePath (Join-Path $dir 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $dir `
  -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'frame-engine-installed.out') `
  -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'frame-engine-installed.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $p.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) { throw 'the installed engine published no session.json, so the installed window has nothing behind it' }
Add-Type -AssemblyName System.Windows.Forms
try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } catch { "Set-DisplayResolution did not run: $($_.Exception.Message)" }
Start-Sleep -Seconds 4
python -m pip install --quiet pillow
$env:PROTO_SESSION = $session
New-Item -ItemType Directory -Force -Path out | Out-Null
$started = Get-Date
try {
  python .github/scripts/screen7_shot.py (Join-Path $dir 'shell\continuum-ui.exe')
  if ($LASTEXITCODE -ne 0) { throw "no window was found for the installed app, so there is nothing to photograph (exit $LASTEXITCODE)" }
} finally {
  if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
  Remove-Item $session -Force -ErrorAction SilentlyContinue
}
# Only the pictures this step wrote: step 13 leaves its own in the same temp folder.
$shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'settings-*.png' | Where-Object { $_.LastWriteTime -gt $started } | Sort-Object LastWriteTime)
if ($shots.Count -eq 0) { throw 'no picture of the installed app was written' }
foreach ($s in $shots) {
  if ($s.Length -lt 20000) { throw ("{0} is only {1} bytes, which is a blank or near-blank frame rather than a screen" -f $s.Name, $s.Length) }
  $name = 'installed-' + $s.Name
  Copy-Item $s.FullName (Join-Path 'out' $name) -Force
  Write-Host ("shot from the installed app: {0} {1} bytes" -f $name, $s.Length)
  "shot from the installed app: $name $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
