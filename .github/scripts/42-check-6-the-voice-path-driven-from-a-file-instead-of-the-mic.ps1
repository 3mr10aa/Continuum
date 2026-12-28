$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$data = Join-Path $app 'data'
$env:CONTINUUM_DATA_DIR             = $data
$env:CONTINUUM_API_SESSION_PATH     = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_WORKSPACE_ROOTS      = Join-Path $app 'workspace'
$env:CONTINUUM_ALLOW_FILE_WRITES    = '1'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
# The engine CHECK 3 started is stopped by the time this runs, and a check that
# accepts "cannot reach the engine" as a pass is not checking the voice path at
# all. So this check starts its own engine, and a stale session from the earlier
# check is removed first so the wait cannot be satisfied by a dead one.
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$log = Join-Path $env:RUNNER_TEMP 'engine6.log'
$err = Join-Path $env:RUNNER_TEMP 'engine6.err'
$p = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app -RedirectStandardOutput $log -RedirectStandardError $err -PassThru
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $p.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) {
  Write-Host '--- engine stdout ---'; Get-Content $log -ErrorAction SilentlyContinue | Write-Host
  Write-Host '--- engine stderr ---'; Get-Content $err -ErrorAction SilentlyContinue | Write-Host
  throw "the engine published no session.json for CHECK 6"
}
# The clip is the one whisper.cpp ships: eleven seconds of JFK, so the answer can
# be held to the words in it. One second of silence passed this check for a day
# while nothing was installed, because an empty transcript and a missing model both
# came out empty.
$wav = Join-Path $env:RUNNER_TEMP 'jfk.wav'
if (-not (Test-Path $wav)) { throw "the JFK clip is missing: the voice step did not fetch it" }
$s = Get-Content $session -Raw | ConvertFrom-Json
$hdr = @{ Authorization = "Bearer $($s.token)" }
# The cheap question first: does the engine, reading the registry that ships, see the
# model as installed? /v1/audio/state answers from the registry and the file on disk
# without loading a model.
$state = Invoke-RestMethod -Uri "$($s.endpoint)/v1/audio/state" -Headers $hdr -TimeoutSec 60
Write-Host ($state | ConvertTo-Json -Depth 6 -Compress)
if (-not $state.ready) { throw "the payload's engine sees no installed voice model: $($state | ConvertTo-Json -Depth 6 -Compress)" }
if (-not (@($state.installed) | Where-Object { $_.id })) { throw "the engine says ready but lists no model: $($state | ConvertTo-Json -Depth 6 -Compress)" }
# Then the window's own voice path, twice, once per engine. The window sends the
# language it was asked for now - PROTO_PREFS carries voice_lang, default Arabic - so
# "ar" must come back through Metro and "en" through whisper tiny.en. One run would
# only prove whichever engine auto happens to mean; two runs prove the routing the
# window actually performs.
$prefs = Join-Path $env:RUNNER_TEMP 'voice6-prefs.json'
function Run-Voice([string]$lang, [string]$clip, [string]$label) {
  @{ voice_lang = $lang } | ConvertTo-Json -Compress | Set-Content -Path $prefs -Encoding utf8NoBOM
  $env:PROTO_PREFS = $prefs
  $env:PROTO_SESSION = $session
  $env:PROTO_VOICE_TEST = $clip
  $outFile = Join-Path $env:RUNNER_TEMP ("voice6-" + $label + ".out")
  $errFile = Join-Path $env:RUNNER_TEMP ("voice6-" + $label + ".err")
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  $voice = Start-Process -FilePath (Join-Path $app 'shell\continuum-ui.exe') -PassThru -NoNewWindow `
    -RedirectStandardOutput $outFile -RedirectStandardError $errFile
  try {
    if (-not $voice.WaitForExit(300000)) {
      Stop-Process -Id $voice.Id -Force -ErrorAction SilentlyContinue
      $partial = ((Get-Content $outFile -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content $errFile -Raw -ErrorAction SilentlyContinue))
      throw "the window did not finish the $label voice path within 300s - a hang, not a slow decode - and printed: $partial"
    }
    $text = ((Get-Content $outFile -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content $errFile -Raw -ErrorAction SilentlyContinue))
  } finally {
    $sw.Stop()
    if (-not $voice.HasExited) { Stop-Process -Id $voice.Id -Force -ErrorAction SilentlyContinue }
  }
  Write-Host "--- $label ($($lang)) in $([math]::Round($sw.Elapsed.TotalSeconds,1))s ---"
  Write-Host $text
  if ($text -notmatch 'VOICE text:') { throw "the window's $label voice path did not transcribe the clip: $text" }
  return $text
}

# English: the sentence in the clip, through tiny.en.
$enOut = Run-Voice 'en' $wav 'english'
$wantEn = 'and so my fellow americans ask not what your country can do for you ask what you can do for your country'
$gotEn = (($enOut -split "`n" | Where-Object { $_ -match 'VOICE text:' }) -join ' ').ToLowerInvariant() -replace '[^a-z0-9]', ' ' -replace '\s+', ' '
if ($gotEn -notmatch [regex]::Escape($wantEn)) { throw "the window's english transcript is not the sentence in the clip. wanted [$wantEn], got [$gotEn]" }

# Arabic: the reference clip, through Metro, character for character. A keyword would
# pass on a transcript that is mostly wrong; this is the whole string.
$arClip = (Resolve-Path 'native/metro/references/audio-6e3f509d-84330a93.wav').Path
$arOut = Run-Voice 'ar' $arClip 'arabic'
$wantAr = 'شيج فيتةn alase ط حاحك'
$gotAr = (($arOut -split "`n" | Where-Object { $_ -match 'VOICE text:' }) -join ' ') -replace '^\s*VOICE text:\s*', '' -replace '\s+$', ''
if ($gotAr -ne $wantAr) { throw "the window's arabic transcript is not the reference text. wanted [$wantAr], got [$gotAr]" }

$line = "CHECK 6: both engines through the shipped window - english via tiny.en and arabic via Metro, each asserted against its own reference text. The window sends the language it was asked for (voice_lang, default ar); auto is not used and means Arabic in this build."
Write-Host $line
$line | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
