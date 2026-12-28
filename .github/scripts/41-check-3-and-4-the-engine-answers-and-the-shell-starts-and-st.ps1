$ErrorActionPreference = 'Stop'
$app  = (Resolve-Path 'package').Path
$data = Join-Path $app 'data'
$env:CONTINUUM_DATA_DIR           = $data
$env:CONTINUUM_API_SESSION_PATH   = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR      = Join-Path $data 'secrets'
$env:CONTINUUM_WORKSPACE_ROOTS    = Join-Path $app 'workspace'
$env:CONTINUUM_ALLOW_FILE_WRITES  = '1'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
$log = Join-Path $env:RUNNER_TEMP 'engine.log'
$err = Join-Path $env:RUNNER_TEMP 'engine.err'
# A session.json from an engine that has since died satisfies "the file exists"
# and sends this check at a closed port. Remove it, so the wait means a live one.
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$p = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app -RedirectStandardOutput $log -RedirectStandardError $err -PassThru
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $p.HasExited) { Start-Sleep -Seconds 2 }
if ($p.HasExited) {
  Write-Host '--- engine stdout ---'; Get-Content $log -ErrorAction SilentlyContinue | Write-Host
  Write-Host '--- engine stderr ---'; Get-Content $err -ErrorAction SilentlyContinue | Write-Host
  throw "the engine exited with code $($p.ExitCode) before publishing a session"
}
if (-not (Test-Path $session)) {
  Write-Host '--- engine stdout ---'; Get-Content $log -ErrorAction SilentlyContinue | Write-Host
  Write-Host '--- engine stderr ---'; Get-Content $err -ErrorAction SilentlyContinue | Write-Host
  throw "the engine published no session.json within 120s"
}
$s = Get-Content $session -Raw | ConvertFrom-Json
$r = Invoke-WebRequest -Uri "$($s.endpoint)/v1/health" -Headers @{ Authorization = "Bearer $($s.token)" } -UseBasicParsing -TimeoutSec 10
Write-Host "GET /v1/health -> $($r.StatusCode)"
Write-Host "$($r.Content)"
if ($r.StatusCode -ne 200) { throw "GET /v1/health returned $($r.StatusCode)" }

$env:PROTO_SESSION = $session
$env:PROTO_OPAQUE = '1'
$shOut = Join-Path $env:RUNNER_TEMP 'shell.out'
$shErr = Join-Path $env:RUNNER_TEMP 'shell.err'
$sh = Start-Process -FilePath (Join-Path $app 'shell\continuum-ui.exe') -WorkingDirectory $app -PassThru -RedirectStandardOutput $shOut -RedirectStandardError $shErr
Start-Sleep -Seconds 12
$shErrText = (Get-Content $shErr -Raw -ErrorAction SilentlyContinue)
if ($sh.HasExited) {
  Stop-Process -Id $p.Id -Force
  Write-Host '--- shell stderr ---'; Write-Host $shErrText
  throw "the shell exited with code $($sh.ExitCode) within 12s of starting"
}
if ($shErrText -match 'panic') {
  Stop-Process -Id $sh.Id -Force; Stop-Process -Id $p.Id -Force
  Write-Host '--- shell stderr ---'; Write-Host $shErrText
  throw "the shell printed a panic in its first 12 seconds"
}
Stop-Process -Id $sh.Id -Force
Stop-Process -Id $p.Id -Force
"check 3 and 4: the engine answered /v1/health, and the shell stayed up for 12s with no panic" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
