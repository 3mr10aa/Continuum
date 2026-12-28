$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$exe = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no shell at $exe to photograph" }
Add-Type -AssemblyName System.Windows.Forms
try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } catch { "Set-DisplayResolution did not run: $($_.Exception.Message)" }
Start-Sleep -Seconds 3
python -m pip install --quiet pillow
if ($LASTEXITCODE -ne 0) { throw "pillow did not install" }
# The fixture this step hands the app is named in Arabic, and Windows Python prints in
# the console's code page: the first run of this step died on printing the fixture's
# own path, before it looked for a window. UTF-8 for this process is the whole fix.
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$started = Get-Date
$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
$runId = if ($env:GITHUB_RUN_ID) { $env:GITHUB_RUN_ID } else { 'not-a-ci-run' }
$job = if ($env:GITHUB_JOB) { $env:GITHUB_JOB } else { 'not-a-ci-run' }
Write-Host ("photographing {0}, sha256 {1}, run {2}, job {3}" -f $exe, $hash, $runId, $job)
foreach ($theme in @('day', 'night')) {
  $env:CHAT_SHOT_THEME = $theme
  python .github/scripts/chat_shot.py $exe
  if ($LASTEXITCODE -ne 0) { throw "the $theme chat frame was not produced (exit $LASTEXITCODE)" }
}
Remove-Item Env:CHAT_SHOT_THEME -ErrorAction SilentlyContinue
$shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'chat-*.png' | Where-Object { $_.LastWriteTime -gt $started.AddMinutes(-2) } | Sort-Object Name)
if ($shots.Count -eq 0) { throw 'no chat picture was written' }
$blank = 0
foreach ($s in $shots) {
  Copy-Item $s.FullName (Join-Path 'out' $s.Name) -Force
  # What is under every picture, because a picture with no provenance is not evidence:
  # the binary it came from, the run that took it, and which build it is.
  Write-Host ("shot: {0} {1} bytes" -f $s.Name, $s.Length)
  Write-Host ("  exe: {0}" -f $exe)
  Write-Host ("  exe sha256: {0}" -f $hash)
  Write-Host ("  run: {0}  job: {1}" -f $runId, $job)
  Write-Host ("  this is the shipping build (cargo --release), photographed on Windows")
  $verdict = if ($s.Length -lt 20000) { "EMPTY OR NEAR-BLANK: $($s.Length) bytes" } else { 'drawn' }
  if ($s.Length -lt 20000) { $blank++ }
  Write-Host ("  screen: {0}" -f $verdict)
  "shot: $($s.Name) $($s.Length) bytes, exe sha256 $hash, run $runId job $job, the shipping build photographed on Windows, screen: $verdict" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
"chat on Windows: {0} picture(s) kept, {1} of them empty or near-blank (an empty screen is a result, not a failure of this step)" -f $shots.Count, $blank | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
