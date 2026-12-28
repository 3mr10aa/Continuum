$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$metro = Join-Path $app 'voice\metro\metro.exe'
# The model lives beside the runner in voice\metro, not in models\ - the first cut of this
# step looked in models\ and threw before it printed anything, and continue-on-error
# reported the step as a success. Every path is printed now, so a failure names what it
# looked for rather than leaving a green step that did nothing.
$model = Join-Path $app "voice\metro\$env:METRO_MODEL_FILE"
$vocab = Join-Path $app 'voice\metro\bpe.vocab'
$pieces = Join-Path $app 'voice\metro\vocab_id_to_piece.tsv'
foreach ($f in @($metro, $model, $vocab, $pieces)) { Write-Host "looking for: $f"; if (-not (Test-Path $f)) { throw "the payload has no $f" } }
$py = Join-Path $app 'py\python.exe'
$terms = @('Revit', 'AutoCAD', 'MCB')
function Read-Clip([string]$clip) {
  return (& $metro --model $model --vocab $vocab --pieces $pieces --audio $clip --text 2>$null | Out-String).Trim()
}
# A program in the tree, not a python -c: the one-liner's traceback lost the line with the
# reason, so a failing pass looked like two lines of noise in the middle of a green step.
New-Item -ItemType Directory -Force -Path (Join-Path $app 'engine\scripts') | Out-Null
Copy-Item 'engine\scripts\glossary_on_clip.py' (Join-Path $app 'engine\scripts') -Force
$clipText = Join-Path $env:RUNNER_TEMP 'clip-raw.txt'
function Correct([string]$text) {
  Set-Content -Path $clipText -Value $text -Encoding utf8NoBOM
  $out = & $py (Join-Path $app 'engine\scripts\glossary_on_clip.py') --text-file $clipText --terms 'Revit,AutoCAD,MCB' 2>&1 | Out-String
  return @($out -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}
foreach ($clip in @('audio-874e8f97-117f5f45.wav', 'audio-7ee809aa-3707d876.wav')) {
  $path = (Resolve-Path (Join-Path 'native/metro/references' $clip)).Path
  $raw = Read-Clip $path
  $said = Correct $raw
  $fixed = if ($said.Count -ge 1) { $said[0] } else { '' }
  $subs = if ($said.Count -ge 2) { $said[1] } else { '' }
  $counts = if ($said.Count -ge 3) { $said[2] } else { '' }
  $before = @($terms | Where-Object { $raw -match [regex]::Escape($_) }).Count
  $after = @($terms | Where-Object { $fixed -match [regex]::Escape($_) }).Count
  Write-Host "--- $clip ---"
  Write-Host "raw       : $raw"
  Write-Host "corrected : $fixed"
  Write-Host "substituted: $subs"
  Write-Host "term recall: $before/3 before the pass, $after/3 after it"
  Write-Host "counts: $counts"
  if (-not $raw) { throw "the runner produced no transcript for $clip" }
  if ($said.Count -lt 3) {
    # Every line, not the first three: a Python traceback puts the reason on its last
    # line, and printing [0] and [1] showed "Traceback" and the file name only.
    Write-Host ($said -join "`n")
    throw "the correction pass did not produce its counts for ${clip}"
  }
  "glossary $clip : $before/3 before, $after/3 after; raw [$raw]; corrected [$fixed]" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
