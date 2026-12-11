# Continuum launcher. Starts the engine, waits for it to publish its session file,
# polls /v1/health with the token from that file, then starts the shell against it.
# Every failure prints its reason and waits for a key, so a broken start is a message
# in this window, never a window that closes.
$ErrorActionPreference = 'Stop'
$app = Split-Path -Parent $MyInvocation.MyCommand.Path
$data = Join-Path $app 'data'
$session = Join-Path $data 'session.json'
$prefs = Join-Path $data 'prefs.json'
$engineOut = Join-Path $data 'engine.out.log'
$engineErr = Join-Path $data 'engine.err.log'
New-Item -ItemType Directory -Force -Path $data | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $app 'workspace') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $app 'models') | Out-Null

$env:CONTINUUM_DATA_DIR = $data
$env:CONTINUUM_API_SESSION_PATH = $session
$env:CONTINUUM_KEY_STORE_DIR = Join-Path $data 'secrets'
$env:CONTINUUM_WORKSPACE_ROOTS = Join-Path $app 'workspace'
$env:CONTINUUM_ALLOW_FILE_WRITES = '1'

function EngineErrorTail {
  if (-not (Test-Path $engineErr)) { return '(the engine wrote nothing)' }
  $lines = @(Get-Content $engineErr -Tail 40 -ErrorAction SilentlyContinue)
  if ($lines.Count -eq 0) { return '(the engine wrote nothing)' }
  return ($lines -join [Environment]::NewLine)
}

function Fail($msg) {
  Write-Host ''
  Write-Host 'Continuum could not start.' -ForegroundColor Red
  Write-Host $msg
  $tail = EngineErrorTail
  if ($tail -ne '(the engine wrote nothing)') {
    Write-Host ''
    Write-Host 'What the engine said:'
    Write-Host $tail -ForegroundColor DarkYellow
  }
  Write-Host ''
  Write-Host 'Press any key to close this window.'
  try { $null = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown') }
  catch { $null = Read-Host 'Press Enter to close this window' }
  exit 1
}

function StartEngine {
  $exe = Join-Path $app 'py\python.exe'
  return Start-Process -FilePath $exe -ArgumentList '-m','continuum_mcp' -WorkingDirectory $app `
    -PassThru -WindowStyle Minimized -RedirectStandardOutput $engineOut -RedirectStandardError $engineErr
}

# Fetches one file with a visible progress line and refuses it unless the SHA256 matches.
# The download goes to .part and is renamed only after the hash check, so a cut-off or
# tampered download can never be left behind looking like a model.
function Get-RemoteFile($url, $dest, $sha256, $bytes) {
  $part = "$dest.part"
  if (Test-Path $part) { Remove-Item $part -Force -ErrorAction SilentlyContinue }
  $client = New-Object System.Net.Http.HttpClient
  $client.Timeout = [TimeSpan]::FromHours(3)
  $stream = $null
  $file = $null
  try {
    $resp = $client.GetAsync($url, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
    if (-not $resp.IsSuccessStatusCode) { throw "the server answered $([int]$resp.StatusCode) for $url" }
    $stream = $resp.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
    $file = [System.IO.File]::Create($part)
    $buf = New-Object byte[] 1048576
    $done = 0
    $lastpct = -1
    while (($n = $stream.Read($buf, 0, $buf.Length)) -gt 0) {
      $file.Write($buf, 0, $n)
      $done += $n
      $pct = [int](100 * $done / $bytes)
      if ($pct -ne $lastpct) {
        Write-Host ("`r  {0,3}%   {1} of {2} MB" -f $pct, [int]($done / 1MB), [int]($bytes / 1MB)) -NoNewline
        $lastpct = $pct
      }
    }
    Write-Host ''
  } finally {
    if ($file) { $file.Close() }
    if ($stream) { $stream.Close() }
    $client.Dispose()
  }
  Write-Host 'Checking the hash...'
  $got = (Get-FileHash -Path $part -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $sha256) {
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw "hash mismatch: expected $sha256, got $got"
  }
  Move-Item -Force $part $dest
}

# Waits until the engine publishes its session file. Returns 'ok', 'exited' or 'timeout'.
function WaitForSession($engine, $seconds) {
  $deadline = (Get-Date).AddSeconds($seconds)
  while (-not (Test-Path $session)) {
    if ($engine.HasExited) { return 'exited' }
    if ((Get-Date) -gt $deadline) { return 'timeout' }
    Start-Sleep -Milliseconds 250
  }
  return 'ok'
}

$python = Join-Path $app 'py\python.exe'
if (-not (Test-Path $python)) { Fail "The bundled Python is missing: $python" }
if (Test-Path $session) { Remove-Item $session -Force -ErrorAction SilentlyContinue }
Remove-Item $engineOut, $engineErr -Force -ErrorAction SilentlyContinue

# Self-check before anything else: the engine's own imports, run in the same interpreter
# that will run the engine. If a module is missing or an extension will not load, its
# traceback is printed here, in this window, instead of surfacing later as "the platform
# is unavailable" with no reason.
Write-Host 'Checking the Python runtime...'
Write-Host "  interpreter: $python"
& $python -c "import sys; print('  sys.path:'); [print('    ' + p) for p in sys.path]" 2>&1 | ForEach-Object { Write-Host $_ }
# The version lookup matters on its own: fastmcp/__init__.py calls version("mcp"), and a
# dist-info that did not survive extraction raises PackageNotFoundError, which IS a
# ModuleNotFoundError - so a missing dist-info shows up as "the SDK is not installed".
$verOut = & $python -c "import importlib.metadata as m; print('  mcp ' + m.version('mcp')); print('  pyjwt ' + m.version('pyjwt'))" 2>&1
if ($LASTEXITCODE -ne 0) {
  Write-Host ''
  Write-Host 'The installed distributions cannot be read. This is the traceback:' -ForegroundColor Red
  $verOut | ForEach-Object { Write-Host $_ }
  Write-Host ''
  Write-Host 'That means a .dist-info folder is missing or damaged in py\Lib\site-packages.' -ForegroundColor Yellow
  Write-Host 'Press any key to close this window.'
  try { $null = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown') } catch { $null = Read-Host 'Press Enter to close' }
  exit 1
}
$verOut | ForEach-Object { Write-Host $_ }
$probeOut = & $python -c "import mcp.server.fastmcp, mcp.types, pydantic, pydantic_core, jwt, pywintypes, win32api, win32con, win32job, continuum_mcp.server; print('runtime ok')" 2>&1
if ($LASTEXITCODE -ne 0) {
  Write-Host ''
  Write-Host 'The Python runtime cannot import what the engine needs. This is the traceback:' -ForegroundColor Red
  $probeOut | ForEach-Object { Write-Host $_ }
  Write-Host ''
  Write-Host 'Nothing has been started. The lines above name the missing piece.' -ForegroundColor Yellow
  Write-Host 'Press any key to close this window.'
  try { $null = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown') } catch { $null = Read-Host 'Press Enter to close' }
  exit 1
}

Write-Host 'Starting the engine...'
$engine = StartEngine
$state = WaitForSession $engine 90

if ($state -eq 'exited') {
  $tail = EngineErrorTail
  if ($tail -match 'CONTINUUM_ALLOW_PLAINTEXT_KEYS') {
    # The protected key store (DPAPI on Windows) is not available on this machine.
    # Retry once in plaintext, and say so out loud: a key kept in plaintext without
    # the person knowing would be worse than a clear message.
    Write-Host ''
    Write-Host 'This machine has no protected key store (Windows DPAPI is unavailable here).' -ForegroundColor Yellow
    Write-Host 'Continuum will keep provider keys as plaintext files in:' -ForegroundColor Yellow
    Write-Host "  $(Join-Path $data 'secrets')" -ForegroundColor Yellow
    Write-Host 'They are readable by anyone who can open that folder. Delete it to remove them.' -ForegroundColor Yellow
    Write-Host 'Starting the engine again in that mode...'
    $env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
    Remove-Item $session -Force -ErrorAction SilentlyContinue
    Remove-Item $engineErr -Force -ErrorAction SilentlyContinue
    $engine = StartEngine
    $state = WaitForSession $engine 90
  }
}

if ($state -eq 'exited') { Fail "The engine stopped before it was ready (exit code $($engine.ExitCode))." }
if ($state -eq 'timeout') { Fail 'The engine did not publish a session file within 90 seconds.' }

$s = Get-Content $session -Raw | ConvertFrom-Json
$endpoint = $s.endpoint
$token = $s.token
if (-not $endpoint -or -not $token) { Fail "The session file has no endpoint or token: $session" }

Write-Host "Engine is up at $endpoint. Waiting for it to answer..."
$ok = $false
$deadline = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $deadline) {
  try {
    $r = Invoke-WebRequest -Uri "$endpoint/v1/health" -Headers @{ Authorization = "Bearer $token" } -UseBasicParsing -TimeoutSec 3
    if ($r.StatusCode -eq 200) { $ok = $true; break }
  } catch { Start-Sleep -Milliseconds 400 }
}
if (-not $ok) { Fail "The engine is running but did not answer /v1/health at $endpoint." }

# Voice needs the speech model on disk; rev18 does not fetch it itself. One download,
# visible, hash-checked, and skippable: without it the app still opens, Transcribe stays off.
$modelDir = Join-Path $app 'models'
New-Item -ItemType Directory -Force -Path $modelDir | Out-Null
$modelFile = Join-Path $modelDir 'ggml-large-v3-turbo-q5_0.bin'
$modelUrl = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin'
$modelSha = '394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2'
$modelBytes = 574041195
if ((-not (Test-Path $modelFile)) -and ($env:CONTINUUM_NO_MODEL -ne '1')) {
  Write-Host ''
  Write-Host 'Voice needs its speech model on this machine, and it is not here yet.' -ForegroundColor Yellow
  Write-Host '  q5_0, 574 MB, one time, from Hugging Face (ggerganov/whisper.cpp).'
  Write-Host '  It downloads with a progress line and is hash-checked before it is used.'
  Write-Host '  Say no and the app still opens; Transcribe stays off until the file is there.'
  # Default is N: nothing is downloaded unless a person presses Y here. A silent or
  # absent answer after 10 seconds means skip, and the app opens with voice off.
  # CONTINUUM_MODEL_DOWNLOAD=1 is the explicit switch for a scripted install.
  $doDownload = ($env:CONTINUUM_MODEL_DOWNLOAD -eq '1')
  if (-not $doDownload) {
    Write-Host 'Press Y to download now, N to skip. Nothing pressed for 10 seconds means skip.' -ForegroundColor Yellow
    $countdown = 10
    try {
      while ($countdown -gt 0) {
        Write-Host ("`r  {0,2}s   Y = download    N = skip   " -f $countdown) -NoNewline
        if ([Console]::KeyAvailable) {
          $k = [Console]::ReadKey($true)
          if ($k.Key -eq [ConsoleKey]::Y) { $doDownload = $true; break }
          if ($k.Key -eq [ConsoleKey]::N) { $doDownload = $false; break }
        }
        Start-Sleep -Milliseconds 1000
        $countdown--
      }
    } catch { $doDownload = $false }
    Write-Host ''
  }
  if ($doDownload) {
    try {
      Get-RemoteFile $modelUrl $modelFile $modelSha $modelBytes
      Write-Host "Voice model in place: $modelFile"
    } catch {
      Write-Host ''
      Write-Host "The voice model did not download: $($_.Exception.Message)" -ForegroundColor Red
      Write-Host 'The app still opens. Transcribe stays off until the file is in place.' -ForegroundColor Yellow
    }
  } else {
    Write-Host 'Skipped. Transcribe stays off until models\ggml-large-v3-turbo-q5_0.bin is there.'
  }
}

Write-Host 'Opening Continuum.'
$env:PROTO_SESSION = $session
$env:PROTO_PREFS = $prefs
$shell = Join-Path $app 'shell\continuum-shell.exe'
if (-not (Test-Path $shell)) { Fail "The shell is missing: $shell" }
# The exe is a mingw build: it imports the mingw C++ runtime, which Windows does not
# have. Without it Windows shows its own "code execution cannot proceed" dialog, which
# says nothing useful, so say the name here instead.
# Exactly what this exe's import tables require: continuum-shell.exe imports libstdc++-6.dll,
# and that DLL imports libgcc_s_seh-1.dll. Neither imports libwinpthread-1.dll, so it is not listed.
$runtimeDlls = @('libstdc++-6.dll', 'libgcc_s_seh-1.dll')
$missingDlls = @()
foreach ($d in $runtimeDlls) {
  if (-not (Test-Path (Join-Path (Join-Path $app 'shell') $d))) { $missingDlls += $d }
}
if ($missingDlls.Count -gt 0) {
  Write-Host ''
  Write-Host ("Warning: shell\ is missing " + ($missingDlls -join ', ') + ".") -ForegroundColor Yellow
  Write-Host 'Those are its C++ runtime and normally sit beside continuum-shell.exe.' -ForegroundColor Yellow
  Write-Host 'Trying to start anyway; if Windows refuses, that is the reason.' -ForegroundColor Yellow
}
Start-Process -FilePath $shell -WorkingDirectory $app
Start-Sleep -Seconds 2
