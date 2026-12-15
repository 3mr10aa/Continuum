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

# The version this folder was installed as. version.txt is written by the build, shipped by
# the installer and replaced by the next update, so it is the one number the window, the
# installer's Programs and Features entry and the update check all agree on.
$versionFile = Join-Path $app 'version.txt'
$appVersion = if (Test-Path $versionFile) { (Get-Content $versionFile -Raw).Trim() } else { '0.0.0' }
Write-Host "Continuum $appVersion"

# Update before the engine and the shell start, so nothing of ours is running while the
# installer replaces files. update.ps1 runs from a copy in the temp folder for the same
# reason: this folder must hold no open file when the setup writes to it.
# CONTINUUM_NO_UPDATE=1 skips this (a machine kept on one build on purpose).
$updater = Join-Path $app 'update.ps1'
if ((Test-Path $updater) -and ($env:CONTINUUM_NO_UPDATE -ne '1')) {
  $tmpUpdater = Join-Path $env:TEMP ("continuum-update-{0}.ps1" -f ([guid]::NewGuid().ToString('N')))
  $psExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
  try {
    Copy-Item $updater $tmpUpdater -Force
    # No console for the check either: it runs hidden, it is not interactive, and what it
    # says goes to a log file beside the update log rather than to a window.
    $checkLog = Join-Path $data 'update-check.log'
    $check = Start-Process -FilePath $psExe -WindowStyle Hidden -Wait -PassThru `
      -RedirectStandardOutput $checkLog -RedirectStandardError "$checkLog.err" -ArgumentList @(
      '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$tmpUpdater`"", '-AppDir', "`"$app`"", '-Check', '-Timeout', '20')
    if ($check.ExitCode -eq 10) {
      Write-Host 'A newer version is published. Installing it before the app opens...' -ForegroundColor Cyan
      $applyLog = Join-Path $data 'update-apply.log'
      $apply = Start-Process -FilePath $psExe -WindowStyle Hidden -Wait -PassThru `
        -RedirectStandardOutput $applyLog -RedirectStandardError "$applyLog.err" -ArgumentList @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$tmpUpdater`"", '-AppDir', "`"$app`"", '-Apply', '-Force', '-Timeout', '900')
      if ($apply.ExitCode -eq 10) {
        $appVersion = if (Test-Path $versionFile) { (Get-Content $versionFile -Raw).Trim() } else { $appVersion }
        Write-Host "Updated. Opening Continuum $appVersion." -ForegroundColor Green
      } elseif ($apply.ExitCode -ne 0) {
        Write-Host 'The update did not apply. Opening the version already installed.' -ForegroundColor Yellow
      }
    } elseif ($check.ExitCode -ne 0) {
      Write-Host 'The update check did not answer. Opening the version already installed.' -ForegroundColor DarkYellow
    }
  } catch {
    Write-Host "The update check did not run: $($_.Exception.Message)" -ForegroundColor DarkYellow
  } finally {
    Remove-Item $tmpUpdater -Force -ErrorAction SilentlyContinue
  }
}

# The launcher runs hidden: Continuum.vbs starts it that way, and a console nobody asked for
# must not appear. That left a slow first start as silence, and silence for a minute is
# indistinguishable from a crash. One small borderless window says what is happening and how
# long it has been happening, and it is closed the moment the shell is started.
$script:splash = $null
$script:splashLabel = $null
$script:splashClosed = $false
function StartSplash {
  if ($script:splash) { return }
  try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $form = New-Object System.Windows.Forms.Form
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $form.Size = New-Object System.Drawing.Size(380, 110)
    $form.BackColor = [System.Drawing.Color]::FromArgb(20, 20, 22)
    $form.TopMost = $true
    $form.ShowInTaskbar = $false
    $label = New-Object System.Windows.Forms.Label
    $label.Dock = [System.Windows.Forms.DockStyle]::Fill
    $label.TextAlign = [System.Drawing.ContentAlignment]::MiddleCenter
    $label.ForeColor = [System.Drawing.Color]::FromArgb(235, 235, 235)
    $label.Font = New-Object System.Drawing.Font('Segoe UI', 10)
    $label.Text = 'Starting Continuum...'
    # Borderless, so there is no close button: a click anywhere is how it is dismissed, and a
    # failure message stays on screen until it is.
    $form.Add_Click({ $script:splashClosed = $true })
    $label.Add_Click({ $script:splashClosed = $true })
    $form.Controls.Add($label)
    $form.Show()
    [System.Windows.Forms.Application]::DoEvents()
    $script:splash = $form
    $script:splashLabel = $label
  } catch {
    # No window system, no splash. The start still works; it is only quieter.
    $script:splash = $null
  }
}
function UpdateSplash([string]$text) {
  if (-not $script:splash) { return }
  try {
    $script:splashLabel.Text = $text
    [System.Windows.Forms.Application]::DoEvents()
  } catch { }
}
function CloseSplash {
  if (-not $script:splash) { return }
  try { $script:splash.Close(); $script:splash.Dispose() } catch { }
  $script:splash = $null
}

function EngineErrorTail {
  if (-not (Test-Path $engineErr)) { return '(the engine wrote nothing)' }
  $lines = @(Get-Content $engineErr -Tail 40 -ErrorAction SilentlyContinue)
  if ($lines.Count -eq 0) { return '(the engine wrote nothing)' }
  return ($lines -join [Environment]::NewLine)
}

function Fail($msg) {
  $tail = EngineErrorTail
  $detail = $msg
  if ($tail -ne '(the engine wrote nothing)') {
    $detail = $detail + [Environment]::NewLine + [Environment]::NewLine + 'What the engine said:' + [Environment]::NewLine + $tail
  }
  Write-Host ''
  Write-Host 'Continuum could not start.' -ForegroundColor Red
  Write-Host $msg
  if ($tail -ne '(the engine wrote nothing)') {
    Write-Host ''
    Write-Host 'What the engine said:'
    Write-Host $tail -ForegroundColor DarkYellow
  }
  if ($script:splash) {
    # A launch from the shortcut has no console at all: this window is the only place a person
    # can read the reason, so it stays until it is clicked, with the reason in it and not just
    # "could not start".
    try {
      $script:splash.Size = New-Object System.Drawing.Size(760, 440)
      $script:splashLabel.TextAlign = [System.Drawing.ContentAlignment]::MiddleLeft
      $script:splashLabel.Padding = New-Object System.Windows.Forms.Padding(18)
    } catch { }
    $script:splashClosed = $false
    UpdateSplash ('Continuum could not start.' + [Environment]::NewLine + [Environment]::NewLine + $detail + [Environment]::NewLine + [Environment]::NewLine + 'Click this window to close it.')
    $deadline = (Get-Date).AddMinutes(10)
    while (-not $script:splashClosed -and (Get-Date) -lt $deadline) {
      try { [System.Windows.Forms.Application]::DoEvents() } catch { break }
      Start-Sleep -Milliseconds 200
    }
    CloseSplash
    exit 1
  }
  Write-Host ''
  Write-Host 'Press any key to close this window.'
  try { $null = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown') }
  catch { $null = Read-Host 'Press Enter to close this window' }
  exit 1
}

# The engine is a console program. "Minimised" is still a window: it appears in the task
# bar, it flashes on start, and a person sees it. Hidden is what a console nobody asked for
# should be - the engine's own output goes to its log file instead.
#
# --api-only: without it the engine also opens its MCP stdio server, and a hidden launch has
# no stdin. The server reads end-of-file at once, returns, and its cleanup stops the HTTP API
# it had just started - so the engine process is still there while nothing answers. That is a
# window that says the engine is running with no engine behind it. --api-only keeps the API
# up for as long as the process lives.
function StartEngine {
  $exe = Join-Path $app 'py\python.exe'
  return Start-Process -FilePath $exe -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app `
    -PassThru -WindowStyle Hidden -RedirectStandardOutput $engineOut -RedirectStandardError $engineErr
}

# A real answer from the engine, not a guess from a process list. Returns the response, or
# $null if the engine never answered 200 inside the window.
function WaitForHealth($endpoint, $token, $seconds) {
  $deadline = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $deadline) {
    try {
      $r = Invoke-WebRequest -Uri "$endpoint/v1/health" -Headers @{ Authorization = "Bearer $token" } -UseBasicParsing -TimeoutSec 3
      if ($r.StatusCode -eq 200) { return $r }
    } catch { }
    Start-Sleep -Milliseconds 400
  }
  return $null
}

# Fetches one file and refuses it unless the SHA256 matches. The download goes to .part and
# is renamed only after the hash check, so a cut-off or tampered download can never be left
# behind looking like a model.
#
# WebClient, not HttpClient: Windows PowerShell 5.1 does not load System.Net.Http by itself,
# so an HttpClient here fails with "cannot find type" on a machine that has no developer
# tools - which is the machine this runs on, and the failure was silent because the console
# this writes to is hidden.
function Get-RemoteFile($url, $dest, $sha256, $bytes) {
  $part = "${dest}.part"
  if (Test-Path $part) { Remove-Item $part -Force -ErrorAction SilentlyContinue }
  $wc = New-Object System.Net.WebClient
  $wc.Headers['User-Agent'] = 'continuum-launcher'
  try {
    Write-Host ("  fetching {0} ({1} MB)..." -f $url, [math]::Round($bytes / 1MB, 1))
    $task = $wc.DownloadFileTaskAsync($url, $part)
    if (-not $task.Wait(3 * 60 * 60 * 1000)) { throw "the download did not finish in three hours" }
  } catch {
    $inner = $_.Exception
    while ($inner -and $inner.InnerException) { $inner = $inner.InnerException }
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw "could not download ${url}: $($inner.Message)"
  } finally {
    $wc.Dispose()
  }
  Write-Host 'Checking the hash...'
  $got = (Get-FileHash -Path $part -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $sha256) {
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw "hash mismatch: expected $sha256, got $got"
  }
  Move-Item -Force $part $dest
}

# Waits until the engine publishes its session file. Returns 'ok', 'exited' or 'stalled'.
#
# There is no fixed budget, and that is the point: a first start on a slow disk, with 652 MB
# of payload being read and scanned for the first time, is slow and perfectly healthy, and a
# clock cannot tell that apart from a crash. Liveness can. The wait ends when the engine
# publishes its session, when the process dies, or when it has produced nothing at all - no
# session, no new bytes in its own log - for three minutes. The person watching gets the
# seconds counted on screen while it waits, so waiting is visibly not the same as nothing.
function WaitForEngine($engine, [int]$idleSeconds = 180) {
  $started = Get-Date
  $lastProgress = Get-Date
  $lastSize = -1
  while ($true) {
    if (Test-Path $session) { return 'ok' }
    if ($engine.HasExited) { return 'exited' }
    $size = 0
    foreach ($f in @($engineOut, $engineErr)) {
      if (Test-Path $f) { try { $size += (Get-Item $f).Length } catch { } }
    }
    if ($size -ne $lastSize) { $lastSize = $size; $lastProgress = Get-Date }
    $waited = [int]((Get-Date) - $started).TotalSeconds
    $idle = [int]((Get-Date) - $lastProgress).TotalSeconds
    UpdateSplash ("Starting Continuum..." + [Environment]::NewLine + "the engine has been starting for $waited s")
    if ($idle -ge $idleSeconds) { return 'stalled' }
    Start-Sleep -Milliseconds 500
  }
}

$python = Join-Path $app 'py\python.exe'
if (-not (Test-Path $python)) { Fail "The bundled Python is missing: $python" }
if (Test-Path $session) { Remove-Item $session -Force -ErrorAction SilentlyContinue }
Remove-Item $engineOut, $engineErr -Force -ErrorAction SilentlyContinue

# Self-check before anything else: the engine's own imports, run in the same interpreter
# that will run the engine. If a module is missing or an extension will not load, its
# traceback is printed here, in this window, instead of surfacing later as "the platform
# is unavailable" with no reason.
StartSplash
UpdateSplash ("Starting Continuum..." + [Environment]::NewLine + 'checking the Python runtime')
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
UpdateSplash ("Starting Continuum..." + [Environment]::NewLine + 'starting the engine')
$engine = StartEngine
$state = WaitForEngine $engine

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
    $state = WaitForEngine $engine
  }
}

if ($state -eq 'exited') { Fail "The engine stopped before it was ready (exit code $($engine.ExitCode))." }
if ($state -eq 'stalled') { Fail 'The engine started but then produced nothing for three minutes: no session file, and nothing new in its own log. Where it stopped:' }

$s = Get-Content $session -Raw | ConvertFrom-Json
$endpoint = $s.endpoint
$token = $s.token
if (-not $endpoint -or -not $token) { Fail "The session file has no endpoint or token: $session" }

Write-Host "Engine is up at $endpoint. Waiting for it to answer..."
$r = WaitForHealth $endpoint $token 90
if (-not $r) { Fail "The engine is running but did not answer /v1/health at $endpoint." }
Write-Host ("  GET /v1/health -> {0}" -f $r.StatusCode)
Write-Host ("  {0}" -f $r.Content)

# One 200 is not enough: an engine that answers once and then stops leaves a window saying it
# is running with nothing behind it. Five seconds later it has to still be answering.
Start-Sleep -Seconds 5
$r2 = WaitForHealth $endpoint $token 20
if (-not $r2) { Fail "The engine answered /v1/health and then stopped answering: nothing would work in the window." }
Write-Host ("  GET /v1/health again, 5s later -> {0}" -f $r2.StatusCode)

# Voice needs the speech model on disk; rev18 does not fetch it itself. One download,
# visible, hash-checked, and skippable: without it the app still opens, Transcribe stays off.
$modelDir = Join-Path $app 'models'
New-Item -ItemType Directory -Force -Path $modelDir | Out-Null
# The model ships inside the installer under a name that carries its hash, and data\voice_models.json
# names it. So this asks the registry whether a model it names is on disk at the size it states,
# instead of looking for a filename of its own: a launcher with its own copy of the name is a
# launcher that disagrees with the registry the engine reads, and it would offer to download
# 574 MB that is already there.
$registryFile = Join-Path $data 'voice_models.json'
$modelName = 'ggml-large-v3-turbo-q5_0-394221709cd5.bin'
$modelFile = Join-Path $modelDir $modelName
$modelUrl = 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin'
$modelSha = '394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2'
$modelBytes = 574041195
function Test-VoiceReady {
  if (-not (Test-Path $registryFile)) { return $false }
  try { $reg = Get-Content $registryFile -Raw | ConvertFrom-Json } catch { return $false }
  foreach ($e in @($reg.models)) {
    if (-not $e -or -not $e.file) { continue }
    $p = Join-Path $data ([string]$e.file)
    if (-not (Test-Path $p)) { continue }
    if ($e.bytes -and ((Get-Item $p).Length -ne [int64]$e.bytes)) { continue }
    return $true
  }
  return $false
}
if ((-not (Test-VoiceReady)) -and (-not (Test-Path $modelFile)) -and ($env:CONTINUUM_NO_MODEL -ne '1')) {
  Write-Host ''
  Write-Host 'Voice needs its speech model on this machine, and it is not here yet.' -ForegroundColor Yellow
  Write-Host '  q5_0, 574 MB, one time, from Hugging Face (ggerganov/whisper.cpp).'
  Write-Host '  It downloads with a progress line and is hash-checked before it is used.'
  Write-Host '  Say no and the app still opens; Transcribe stays off until the file is there.'
  # Default is N: nothing is downloaded unless a person presses Y here. A silent or
  # absent answer after 10 seconds means skip, and the app opens with voice off.
  # CONTINUUM_MODEL_DOWNLOAD=1 is the explicit switch for a scripted install.
  #
  # A launch from the shortcut has no console at all (Continuum.vbs starts this hidden), so
  # there is nobody to answer a question and nothing to wait for: asking would only add ten
  # seconds to every start until the model exists. The question is asked only where someone
  # can actually see it - a launcher run from a terminal by hand.
  $canAsk = $true
  try { $null = [Console]::KeyAvailable } catch { $canAsk = $false }
  $doDownload = ($env:CONTINUUM_MODEL_DOWNLOAD -eq '1')
  if ((-not $doDownload) -and (-not $canAsk)) {
    Write-Host 'No console to ask in, so the voice model is left for later. Transcribe stays off until it is there.'
  }
  if ((-not $doDownload) -and $canAsk) {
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
      # The same registry line the build writes, so a machine that downloaded it and a machine
      # that was installed with it end up identical.
      $line = [ordered]@{
        models = @([ordered]@{
          id = 'whisper-large-v3-turbo-q5_0'; label = 'Whisper large-v3-turbo q5_0'
          backend = 'whisper-ggml'; file = ('../models/' + $modelName)
          bytes = $modelBytes; sha256 = $modelSha; languages = @('ar', 'en')
          note = 'Downloaded on this machine by the launcher.'
        })
      }
      ($line | ConvertTo-Json -Depth 6) | Set-Content -Path $registryFile -Encoding utf8
    } catch {
      Write-Host ''
      Write-Host "The voice model did not download: $($_.Exception.Message)" -ForegroundColor Red
      Write-Host 'The app still opens. Transcribe stays off until the file is in place.' -ForegroundColor Yellow
    }
  } else {
    Write-Host ("Skipped. Transcribe stays off until models\" + $modelName + ' is there.')
  }
}

CloseSplash
Write-Host 'Opening Continuum.'
$env:PROTO_SESSION = $session
$env:PROTO_PREFS = $prefs
# Which interface opens. This build carries both: the one that was always here and the
# newer one. The choice is one word in data\ui.txt, written by the Settings row in either
# interface, and it takes effect the next time this launcher runs. The newer one is what
# opens first on a fresh install.
$uiFile = Join-Path $data 'ui.txt'
$ui = if (Test-Path $uiFile) { ((Get-Content $uiFile -Raw) -replace '\s', '').ToLower() } else { 'slint' }
if ($ui -ne 'iced' -and $ui -ne 'slint') { $ui = 'slint' }
$shellExe = if ($ui -eq 'iced') { 'continuum-shell.exe' } else { 'continuum-ui.exe' }
$otherExe = if ($ui -eq 'iced') { 'continuum-ui.exe' } else { 'continuum-shell.exe' }
$shell = Join-Path $app ("shell\" + $shellExe)
if (-not (Test-Path $shell)) {
  # The chosen interface is missing: open the other one and say so, rather than stopping
  # a person at a file name they cannot act on.
  $other = Join-Path $app ("shell\" + $otherExe)
  if (Test-Path $other) {
    Write-Host ("The " + $ui + " interface is missing from this install; opening the other one.") -ForegroundColor Yellow
    $shell = $other
  } else {
    Fail "The shell is missing: $shell"
  }
}
# The shell is an MSVC build and imports the Microsoft Visual C++ 2015-2022 x64 runtime
# (MSVCP140.dll and VCRUNTIME140.dll). Windows does not always have it; the installer
# provides it. If it is missing, say that in one sentence instead of naming files.
$vcDlls = @('MSVCP140.dll', 'VCRUNTIME140.dll')
$vcMissing = @()
foreach ($d in $vcDlls) {
  $beside = Join-Path (Join-Path $app 'shell') $d
  $system = Join-Path $env:WINDIR ("System32\" + $d)
  if ((-not (Test-Path $beside)) -and (-not (Test-Path $system))) { $vcMissing += $d }
}
if ($vcMissing.Count -gt 0) {
  Write-Host ''
  Write-Host 'Continuum needs the Microsoft Visual C++ runtime (2015-2022 x64).' -ForegroundColor Yellow
  Write-Host 'The installer provides it; if you moved this folder by hand, install it from Microsoft first.' -ForegroundColor Yellow
}
Start-Process -FilePath $shell -WorkingDirectory $app
Start-Sleep -Seconds 2
