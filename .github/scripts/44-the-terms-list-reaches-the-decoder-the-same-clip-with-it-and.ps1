$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$cli = Join-Path $app 'voice\whisper-cli.exe'
$model = Join-Path $app "models\$env:VOICE_MODEL_FILE"
$clip = Join-Path $env:RUNNER_TEMP 'jfk.wav'
if (-not (Test-Path $clip)) { throw "no clip at $clip" }
$terms = (& (Join-Path $app 'py\python.exe') -c "import sys; sys.path.insert(0, r'$app'); from continuum_mcp import voice; print(voice.terms_prompt())" 2>&1 | Out-String).Trim()
Write-Host "terms prompt ($($terms.Length) chars): $terms"
function Run-Once([string]$label, [string]$prompt) {
  $out = Join-Path $env:RUNNER_TEMP "terms-$label"
  $cliArgs = @('-m', $model, '-f', $clip, '-l', 'en', '-otxt', '-of', $out, '-nt', '-np')
  if ($prompt) { $cliArgs += @('--prompt', $prompt) }
  $said = & $cli @cliArgs 2>&1 | Out-String
  $code = $LASTEXITCODE
  $text = if (Test-Path "$out.txt") { (Get-Content "$out.txt" -Raw).Trim() } else { '' }
  Write-Host "--- $label (exit $code) ---"
  Write-Host "text: $text"
  if (-not $text) { Write-Host "runner said: $said" }
  return $text
}
$without = Run-Once 'without' ''
$with = Run-Once 'with' $terms
# Two empty transcripts compare equal, and that used to read as "the prompt changed nothing".
if (-not $without) { throw "the run without the prompt produced no transcript, so there is nothing to compare" }
if (-not $with) { throw "the run with the prompt produced no transcript, so there is nothing to compare" }
if (-not $terms) { throw "the engine built an empty term prompt, so this step would compare two identical runs" }
if ($without -eq $with) {
  Write-Host "the two transcripts are identical - this clip carries no term the list changes"
} else {
  Write-Host "the two transcripts differ: the prompt changed the decode"
}
"terms prompt on the shipped runner: with [$with] without [$without]" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
