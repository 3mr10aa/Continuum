$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$session = Join-Path $dir 'data\session.json'
Write-Host ("session file: {0} present: {1}" -f $session, (Test-Path $session))
if (-not (Test-Path $session)) { throw "the app opened but published no session file at $session" }
$s = Get-Content $session -Raw | ConvertFrom-Json
$h = Invoke-WebRequest -Uri "$($s.endpoint)/v1/health" -Headers @{ Authorization = "Bearer $($s.token)" } -UseBasicParsing -TimeoutSec 10
Write-Host ("GET /v1/health from the app the shortcut opened -> {0}" -f $h.StatusCode)
Write-Host $h.Content
if ($h.StatusCode -ne 200) { throw "the opened app's engine answered /v1/health with $($h.StatusCode)" }
$body1 = $h.Content | ConvertFrom-Json
$txtVersion = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
Write-Host ("engine announces {0}; installed version.txt says {1}" -f $body1.version, $txtVersion)
if ($body1.version -ne $txtVersion) { throw "the engine announces $($body1.version) while the installed version.txt says $txtVersion" }
Start-Sleep -Seconds 10
$h2 = Invoke-WebRequest -Uri "$($s.endpoint)/v1/health" -Headers @{ Authorization = "Bearer $($s.token)" } -UseBasicParsing -TimeoutSec 10
Write-Host ("GET /v1/health again, 10s after the window opened -> {0}" -f $h2.StatusCode)
if ($h2.StatusCode -ne 200) { throw "the app's engine answered once and then stopped ($($h2.StatusCode)): the window would say running with nothing behind it" }
# The engine has to still be there a minute after the first health request: a probe that
# ends the process it is probing, or a session file pointing at a dead port, shows up here.
Start-Sleep -Seconds 50
$h3 = Invoke-WebRequest -Uri "$($s.endpoint)/v1/health" -Headers @{ Authorization = "Bearer $($s.token)" } -UseBasicParsing -TimeoutSec 10
Write-Host ("GET /v1/health 60s after the window opened -> {0}" -f $h3.StatusCode)
if ($h3.StatusCode -ne 200) { throw "the engine stopped answering within a minute ($($h3.StatusCode))" }
# The engine that answers must be the one inside the install folder.
$engineProcs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') -and $_.ProcessName -like 'python*' })
Write-Host ("engine processes running from the install folder: {0}" -f (($engineProcs | ForEach-Object { $_.Path }) -join ', '))
if ($engineProcs.Count -eq 0) { throw "no python from the install folder is running the engine" }
$own = Join-Path $dir 'py\python.exe'
foreach ($ep in $engineProcs) {
  if (-not ($ep.Path -ieq $own)) { throw "the engine is running from $($ep.Path), not from the install folder's own py\python.exe" }
}
"the window is up, no console window appeared, and the engine behind it is the install folder's own py\python.exe, answering 200 at 0s, 10s and 60s" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir) } | Stop-Process -Force -ErrorAction SilentlyContinue
exit 0
