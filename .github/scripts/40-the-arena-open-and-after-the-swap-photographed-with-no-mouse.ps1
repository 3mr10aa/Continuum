$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$exe = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no shell at $exe to photograph" }
$fixture = (Resolve-Path 'shell-slint/fixtures/arena-fixture.json').Path
Add-Type -AssemblyName System.Windows.Forms
try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } catch { "Set-DisplayResolution did not run: $($_.Exception.Message)" }
Start-Sleep -Seconds 3
python -m pip install --quiet pillow
if ($LASTEXITCODE -ne 0) { throw "pillow did not install" }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$started = Get-Date
foreach ($view in @('open','swap')) {
  Write-Host "photographing the arena, $view"
  python .github/scripts/arena_shot.py $exe $fixture $view
  if ($LASTEXITCODE -ne 0) { throw "the arena $view frame was not produced (exit $LASTEXITCODE)" }
}
$shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'arena-*.png' | Where-Object { $_.LastWriteTime -gt $started.AddMinutes(-2) } | Sort-Object LastWriteTime)
if ($shots.Count -eq 0) { throw 'no arena picture was written' }
foreach ($s in $shots) {
  if ($s.Length -lt 20000) { throw ("{0} is only {1} bytes, which is a blank or near-blank frame rather than a screen" -f $s.Name, $s.Length) }
  Copy-Item $s.FullName (Join-Path 'out' $s.Name) -Force
  Write-Host ("shot: {0} {1} bytes" -f $s.Name, $s.Length)
  "shot: $($s.Name) $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
