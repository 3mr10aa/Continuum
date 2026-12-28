# It reports rather than gates, but a proof that fails and writes nothing leaves a
# summary that reads as a proof that passed - and this one failed in four runs in a row
# without a word in the summary. The line goes in first; then the step is red like any
# other, and continue-on-error is what keeps the run going.
trap {
  "installed voice: FAILED, and this step does not gate the run - $($_.Exception.Message)" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
  exit 1
}
$ErrorActionPreference = 'Stop'
# The proof Amr asked for, on the installed tree and nothing else: the engine the
# installer put on disk, the registry line it shipped, the whisper-cli.exe beside
# it, and the 574 MB model in {app}\models. Nothing is fetched here and nothing is
# copied in; if the installer got any of it wrong, this step says so.
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$data = Join-Path $dir 'data'
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
foreach ($rel in @('voice\whisper-cli.exe','voice\whisper.dll','voice\ggml.dll','voice\ggml-base.dll',
                   "models\$env:VOICE_MODEL_FILE",'data\voice_models.json','LICENSE','NOTICE','CREDITS.md')) {
  if (-not (Test-Path (Join-Path $dir $rel))) { throw "the installed folder is missing $rel" }
}
$installedModel = (Get-Item (Join-Path $dir "models\$env:VOICE_MODEL_FILE")).Length
if ($installedModel -ne [int64]$env:VOICE_MODEL_BYTES) { throw "the installed model is $installedModel bytes, not $env:VOICE_MODEL_BYTES" }
$env:CONTINUUM_DATA_DIR             = $data
$env:CONTINUUM_API_SESSION_PATH     = $session
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_WORKSPACE_ROOTS      = Join-Path $dir 'workspace'
$env:CONTINUUM_ALLOW_FILE_WRITES    = '1'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
$log = Join-Path $env:RUNNER_TEMP 'engine-voice.log'
$err = Join-Path $env:RUNNER_TEMP 'engine-voice.err'
$p = Start-Process -FilePath (Join-Path $dir 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $dir -RedirectStandardOutput $log -RedirectStandardError $err -PassThru
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $p.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) {
  Write-Host '--- engine stdout ---'; Get-Content $log -ErrorAction SilentlyContinue | Write-Host
  Write-Host '--- engine stderr ---'; Get-Content $err -ErrorAction SilentlyContinue | Write-Host
  if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
  throw 'the installed engine published no session.json'
}
$s = Get-Content $session -Raw | ConvertFrom-Json
$hdr = @{ Authorization = "Bearer $($s.token)" }
$state = Invoke-RestMethod -Uri "$($s.endpoint)/v1/audio/state" -Headers $hdr -TimeoutSec 60
Write-Host ($state | ConvertTo-Json -Depth 6 -Compress)
if (-not $state.ready) { throw "the installed app sees no installed voice model: $($state | ConvertTo-Json -Depth 6 -Compress)" }
# The installed window's own path, cold: the engine, registry, runner and model the
# installer put on disk, and the window that talks to them.
#
# The clip is English, so the window is told the language is English. Without a prefs
# file the window falls back to the language of the person's last own messages -
# Arabic when there are none - and asks the engine for "ar", which in this registry is
# Metro, an Arabic CTC model. An English clip through Metro gives the same short line
# every time, and that is exactly what five runs reported: this step was measuring the
# Arabic route against English audio and calling the result a voice failure. CHECK 6
# sets the same thing the same way; this is the installed copy of it.
$prefs = Join-Path $env:RUNNER_TEMP 'installed-voice-prefs.json'
@{ voice_lang = 'en' } | ConvertTo-Json -Compress | Set-Content -Path $prefs -Encoding utf8NoBOM
$env:PROTO_PREFS = $prefs
$env:PROTO_SESSION = $session
$env:PROTO_VOICE_TEST = (Join-Path $env:RUNNER_TEMP 'jfk.wav')
# The clip is transcribed twice in this one job, cold then warm, because a single
# number cannot tell a first-load cost from a regression: 38.6s on 8a90cd6 and 70.6s
# on 48be356 are the same model, the same clip and the same words. If the second pass
# is near the old number the first pass paid a one-time cost (disk, page cache, model
# mapping) and that is an expectation to document. If both passes are slow, something
# regressed. Neither answer is assumed here; the two numbers decide.
$times = @()
$texts = @()
foreach ($pass in 1, 2) {
  $label = if ($pass -eq 1) { 'cold' } else { 'warm' }
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  # The same ceiling CHECK 6 has, for the same reason: this call waited on the
  # window with no limit, hung nine minutes on a run that had already built its
  # installer, and only the upload step's if: always() saved the artifact.
  $outFile = Join-Path $env:RUNNER_TEMP "installed-voice-$pass.out"
  $errFile = Join-Path $env:RUNNER_TEMP "installed-voice-$pass.err"
  $installed = Start-Process -FilePath (Join-Path $dir 'shell\continuum-ui.exe') -PassThru -NoNewWindow `
    -RedirectStandardOutput $outFile -RedirectStandardError $errFile
  if (-not $installed.WaitForExit(300000)) {
    Stop-Process -Id $installed.Id -Force -ErrorAction SilentlyContinue
    throw "the installed window did not finish the voice path within 300s on pass $pass - a hang, not a slow decode"
  }
  $out = ((Get-Content $outFile -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content $errFile -Raw -ErrorAction SilentlyContinue))
  $sw.Stop()
  Write-Host ("--- pass {0} ({1}) ---" -f $pass, $label)
  Write-Host $out
  if ($out -notmatch 'VOICE text:') { throw "the installed window did not transcribe the clip on pass ${pass}: $out" }
  $want = 'and so my fellow americans ask not what your country can do for you ask what you can do for your country'
  $got = (($out -split "`n" | Where-Object { $_ -match 'VOICE text:' }) -join ' ').ToLowerInvariant() -replace '[^a-z0-9]', ' ' -replace '\s+', ' '
  if ($got -notmatch [regex]::Escape($want)) { throw "the installed window's transcript on pass ${pass} is not the sentence in the clip. wanted [$want], got [$got]" }
  $times += [math]::Round($sw.Elapsed.TotalSeconds, 1)
  $texts += (($out -split "`n" | Where-Object { $_ -match 'VOICE text:' }) -join ' ')
}
if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
# The same clip through the same model must give the same words; a difference here is
# a nondeterminism nobody has looked for yet.
if ($texts[0] -ne $texts[1]) { throw ("the two passes produced different words: cold [{0}] warm [{1}]" -f $texts[0], $texts[1]) }
$line = "the installed app transcribed the clip twice in the same job, whole UI process start to exit (what a person waits, not the transcription alone): cold $($times[0])s, warm $($times[1])s, same engine and same model, the same words both times: $($texts[0])"
Write-Host $line
$line | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
