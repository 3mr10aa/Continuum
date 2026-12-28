$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$exe = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no shell at $exe to photograph" }
Add-Type -AssemblyName System.Windows.Forms
try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } catch { "Set-DisplayResolution did not run: $($_.Exception.Message)" }
Start-Sleep -Seconds 3
python -m pip install --quiet pillow
if ($LASTEXITCODE -ne 0) { throw "pillow did not install" }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
# Prove the check fails when it should before trusting it when it passes: two
# synthetic pictures, three chips and one wide chip, through the same code the frame
# uses. A check that cannot fail is not a check.
python .github/scripts/about_shot.py --self-test
if ($LASTEXITCODE -ne 0) { throw "the About check's own self-test failed, so its tick would mean nothing (exit $LASTEXITCODE)" }
"about: the control check tells three controls from one, proved on drawn pictures, and refuses a bordered box with nothing inside it" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
$started = Get-Date
$code = 0
try {
  python .github/scripts/about_shot.py $exe
  $code = $LASTEXITCODE
} finally {
  # The picture is copied out before the assertion is allowed to fail the step. A
  # frame that fails its own check is the one most worth looking at, and the first
  # time this step ran red there was no picture to look at because the copy came
  # after the throw.
  $shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'about-*.png' | Where-Object { $_.LastWriteTime -gt $started.AddMinutes(-2) } | Sort-Object LastWriteTime)
  foreach ($s in $shots) {
    Copy-Item $s.FullName (Join-Path 'out' $s.Name) -Force
    Write-Host ("shot: {0} {1} bytes" -f $s.Name, $s.Length)
    "shot: $($s.Name) $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
  }
}
if ($code -ne 0) { throw "the About frame was not produced, or a region that must carry ink did not (exit $code)" }
if ($shots.Count -eq 0) { throw 'no About picture was written' }
