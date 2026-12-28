$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$exe = Join-Path $dir 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no installed shell at $exe" }
$prefs = Join-Path $env:RUNNER_TEMP 'pick-fallback-prefs.json'
@{ voice_lang = 'ar'; ui_lang = 'en'
   model_pick = @{ kind = 'named'; provider = 'openai'
                   model = 'a-model-this-build-does-not-have'; base_url = '' } } |
  ConvertTo-Json -Depth 4 -Compress | Set-Content -Path $prefs -Encoding utf8NoBOM
Write-Host "stored pick: $(Get-Content $prefs -Raw)"
$env:PROTO_SELFTEST = '1'
$env:PROTO_PREFS = $prefs
try {
  $out = (& $exe 2>&1 | Out-String)
} finally {
  Remove-Item Env:PROTO_SELFTEST -ErrorAction SilentlyContinue
  Remove-Item Env:PROTO_PREFS -ErrorAction SilentlyContinue
}
Write-Host $out
$line = (@($out -split "`n" | Where-Object { $_ -match 'PICKSTORE ' }) | Select-Object -First 1)
if (-not $line) {
  throw "no PICKSTORE line came back, so this step answered nothing and must not be green"
} elseif ($line -match 'PICKSTORE fallback:.*-> automatic') {
  Write-Host "ANSWER: the stored pick named a model this build does not have, and the app opened on automatic"
} elseif ($line -match 'PICKSTORE restored') {
  Write-Host "ANSWER: the app kept a pick this build does not have - $line"
} elseif ($line -match 'PICKSTORE none') {
  throw "the stored pick was not read at all, so the case was never run: $line"
} else {
  throw "unexpected pick line, so this step answered nothing: $line"
}
"pick fallback: $line" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
