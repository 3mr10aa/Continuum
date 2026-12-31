$ErrorActionPreference = 'Stop'
# The chat screen, and the operations behind an answer.
#
# The engine has streamed what it was doing - the tool it called, the model it fell back
# from, the window it had to shorten - since the first version of the route, and the window
# matched four event names and dropped the rest. This frame is the only way to see whether
# the arrow that now carries them is drawn, whether it opens, and whether what it opens
# reads as the engine's words rather than as a wall of them.
#
# The fixture carries the operations, so the frame shows a message that really has some. A
# picture of a chat with no arrow in it proves nothing about the arrow.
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
$started = Get-Date
# Closed first, then open: one frame of the transcript as it arrives, and one with the
# working shown. Two pictures because the arrow's whole claim is that it changes something.
foreach ($state in @('closed','open')) {
  Write-Host "photographing the chat, operations $state"
  if ($state -eq 'open') { $env:PROTO_OPS_OPEN = '1' } else { Remove-Item Env:\PROTO_OPS_OPEN -ErrorAction SilentlyContinue }
  python .github/scripts/chat_shot.py $exe
  if ($LASTEXITCODE -ne 0) { throw "the chat frame with operations $state was not produced (exit $LASTEXITCODE)" }
}
Remove-Item Env:\PROTO_OPS_OPEN -ErrorAction SilentlyContinue
$shots = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'chat-*.png' | Where-Object { $_.LastWriteTime -gt $started.AddMinutes(-2) } | Sort-Object LastWriteTime)
if ($shots.Count -eq 0) { throw 'no chat picture was written' }
foreach ($s in $shots) {
  if ($s.Length -lt 20000) { throw ("{0} is only {1} bytes, which is a blank or near-blank frame rather than a screen" -f $s.Name, $s.Length) }
  Copy-Item $s.FullName (Join-Path 'out' $s.Name) -Force
  Write-Host ("shot: {0} {1} bytes" -f $s.Name, $s.Length)
  "shot: $($s.Name) $($s.Length) bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
