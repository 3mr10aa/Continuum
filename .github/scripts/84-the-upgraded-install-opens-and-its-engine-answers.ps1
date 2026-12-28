$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
foreach ($k in @('CONTINUUM_LOCAL_LLAMA_BINARY','CONTINUUM_LOCAL_LLAMA_DIR','CONTINUUM_LOCAL_MODELS_DIR','CONTINUUM_LOCAL_ALLOW_DOWNLOAD','CONTINUUM_DATA_DIR','CONTINUUM_API_SESSION_PATH')) {
  if (Test-Path "Env:$k") { throw "this step inherits $k, so what the upgraded app finds would not be what a person's app finds" }
}
# Whatever the installer left running goes first, so what opens below is this launch and
# nothing else.
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3
# The previous release's session file would answer for an engine that is not this one,
# so it goes before the launch and has to come back.
$session = Join-Path $dir 'data\session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$vbs = Join-Path $dir 'Continuum.vbs'
$w = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList "`"$vbs`"" -PassThru
Write-Host ("launched the upgraded app through wscript, pid {0}" -f $w.Id)
$shell = $null
$deadline = (Get-Date).AddSeconds(900)
while ((Get-Date) -lt $deadline) {
  $shell = Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($shell) { $shell.Refresh(); if ($shell.MainWindowHandle -ne 0) { break } }
  Start-Sleep -Seconds 2
}
if (-not $shell) {
  foreach ($f in @('data\engine.out.log','data\engine.err.log','data\launcher.log')) {
    $lp = Join-Path $dir $f
    if (Test-Path $lp) { Write-Host "--- ${f} ---"; Get-Content $lp -Tail 40 | Write-Host } else { Write-Host "--- ${f}: not written ---" }
  }
  throw 'the upgraded install did not open: no shell window after 15 minutes'
}
Write-Host ("window: pid {0}, handle {1}, title '{2}'" -f $shell.Id, $shell.MainWindowHandle, $shell.MainWindowTitle)
$deadline = (Get-Date).AddSeconds(240)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) { throw "the upgraded app published no session file at $session, so its engine did not start" }
$s = Get-Content $session -Raw | ConvertFrom-Json
$h = Invoke-WebRequest -Uri "$($s.endpoint)/v1/health" -Headers @{ Authorization = "Bearer $($s.token)" } -UseBasicParsing -TimeoutSec 30
Write-Host ("GET /v1/health on the upgraded install -> {0}" -f $h.StatusCode)
Write-Host $h.Content
if ($h.StatusCode -ne 200) { throw "the upgraded install's engine answered /v1/health with $($h.StatusCode)" }
$body = $h.Content | ConvertFrom-Json
if ($body.version -ne $env:CONTINUUM_VERSION) { throw "the upgraded install's engine announces $($body.version), not $env:CONTINUUM_VERSION" }
$own = Join-Path $dir 'py\python.exe'
$engineProcs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like 'python*' })
Write-Host ("engine processes running from the install folder: {0}" -f (($engineProcs | ForEach-Object { $_.Path }) -join ', '))
if ($engineProcs.Count -eq 0) { throw 'the window opened but no engine from the install folder is running' }
foreach ($ep in $engineProcs) { if (-not ($ep.Path -ieq $own)) { throw "the engine is running from $($ep.Path), not the install folder's own py\python.exe" } }
"upgrade: the upgraded install opened a window, and its own engine answered /v1/health with $($body.version)" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
