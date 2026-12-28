$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$exe = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no shell at $exe to photograph" }
python -m pip install --quiet pillow
if ($LASTEXITCODE -ne 0) { throw "pillow did not install" }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$started = Get-Date
$code = 0
$shots = @()
try {
  python .github/scripts/head_shot.py $exe
  $code = $LASTEXITCODE
} finally {
  # The pictures are copied before the check is allowed to fail the step: a frame
  # that failed its own check is the one most worth looking at.
  $shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'head-*.png' | Where-Object { $_.LastWriteTime -gt $started.AddMinutes(-2) } | Sort-Object LastWriteTime)
  foreach ($s in $shots) {
    Copy-Item $s.FullName (Join-Path 'out' $s.Name) -Force
    Write-Host ("shot: {0} {1} bytes" -f $s.Name, $s.Length)
    "shot: $($s.Name) $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
  }
}
if ($shots.Count -eq 0) { throw 'no head-row picture was written' }
if ($code -ne 0) { throw "the head row's frames did not pass their own check (exit $code): closed is not the button alone, opening changed nothing, or a press away from the row did not close it" }
