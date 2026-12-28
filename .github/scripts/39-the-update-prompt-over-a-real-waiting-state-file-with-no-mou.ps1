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
# The version the prompt is told about: this build's number with the last place moved on
# by one, which is the rule the next cut will follow anyway.
$parts = $env:CONTINUUM_VERSION.Split('.')
$env:PROTO_NEXT_VERSION = "{0}.{1}.{2}" -f $parts[0], $parts[1], ([int]$parts[2] + 1)
$started = Get-Date
python .github/scripts/update_prompt_shot.py $exe
if ($LASTEXITCODE -ne 0) { throw "the update prompt frame was not produced (exit $LASTEXITCODE)" }
$shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'update-prompt-*.png' | Where-Object { $_.LastWriteTime -gt $started.AddMinutes(-2) } | Sort-Object LastWriteTime)
if ($shots.Count -eq 0) { throw 'no update-prompt picture was written' }
foreach ($s in $shots) {
  if ($s.Length -lt 20000) { throw ("{0} is only {1} bytes, which is a blank or near-blank frame rather than a screen" -f $s.Name, $s.Length) }
  Copy-Item $s.FullName (Join-Path 'out' $s.Name) -Force
  Write-Host ("shot: {0} {1} bytes" -f $s.Name, $s.Length)
  "shot: $($s.Name) $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
