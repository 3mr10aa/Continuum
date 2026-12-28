$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$exe = Join-Path $dir 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no installed shell at $exe" }
$bat = Join-Path $dir 'Continuum.bat'
if (-not (Test-Path $bat)) { throw "the install has no Continuum.bat beside the exe, so the pill has nothing to start" }
Write-Host "launcher beside the exe: $bat"
# Nothing running first: the press is what has to start the engine.
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
$prefs = Join-Path $env:RUNNER_TEMP 'pill-prefs.json'
@{ voice_lang = 'ar'; ui_lang = 'en' } | ConvertTo-Json -Compress | Set-Content -Path $prefs -Encoding utf8NoBOM
# The launcher hands the shell PROTO_SESSION before it opens it, so the shell can ask the
# engine's health route which port it landed on. Without it the first run of this step
# pressed Start, the launcher started the engine and the engine answered health 200 -
# and the shell still drew «cannot ask the engine», because it had no session path to ask
# on. The step failed on a signal it had made unreachable, not on the pill.
$session = Join-Path $dir 'data\session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$env:PROTO_ENGINE_PRESS = '1'
$env:PROTO_PREFS = $prefs
$env:PROTO_SESSION = $session
$out = Join-Path $env:RUNNER_TEMP 'pill-press.out'
try {
  $p = Start-Process -FilePath $exe -PassThru -NoNewWindow -RedirectStandardOutput $out -RedirectStandardError ($out + '.err')
  if (-not $p.WaitForExit(90000)) {
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    throw "the press did not finish within 90s - a hang, not a slow start"
  }
  $code = $p.ExitCode
} finally {
  Remove-Item Env:PROTO_ENGINE_PRESS -ErrorAction SilentlyContinue
  Remove-Item Env:PROTO_PREFS -ErrorAction SilentlyContinue
  Remove-Item Env:PROTO_SESSION -ErrorAction SilentlyContinue
}
$text = ((Get-Content $out -Raw -ErrorAction SilentlyContinue) + "`n" + (Get-Content ($out + '.err') -Raw -ErrorAction SilentlyContinue))
Write-Host $text
$lines = @($text -split "`n" | Where-Object { $_ -match 'ENGINE PRESS' })
$lines | ForEach-Object { Write-Host $_ }
$lines | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
# The verdict read here is the shell's own, and the session file is the fact under it.
#
# It used to be the launcher's line, "Engine is up at $endpoint". That line is printed
# by launcher.ps1:408, further down a path the shell can end first: the press spawns
# Continuum.bat, the launcher starts the engine, and the shell exits the moment its own
# state line says up - taking the launcher's remaining output with it. Same script,
# same tree, opposite results: the step passed at 73abd71 and failed at 7406be0, and the
# failing run's own text carried "ENGINE PRESS DONE: up=true" while the check demanded
# a line from the other process. A check that races a sibling process is a flake, and a
# flake on the path a person double-clicks is worse than no check.
if ($text -notmatch 'ENGINE PRESS DONE: up=true') {
  Write-Host 'the engine logs, so the next failure names itself:'
  foreach ($f in @((Join-Path $dir 'data\engine.err.log'), (Join-Path $dir 'data\engine.out.log'))) {
    if (Test-Path $f) { Write-Host "--- $f"; Get-Content $f -Tail 40 | ForEach-Object { Write-Host $_ } }
  }
  throw "the pill's press never reached running - the shell's own state line never said up=true (exit $code): $text"
}
# Up, and the file it reads to find the engine. A shell that says up without a session
# is a window drawing «cannot ask the engine», which is the state this step exists to
# rule out. The engine may still be publishing it as the shell exits, so it is waited
# for rather than assumed.
$deadline = (Get-Date).AddSeconds(20)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
if (-not (Test-Path $session)) {
  Write-Host 'the engine logs, so the next failure names itself:'
  foreach ($f in @((Join-Path $dir 'data\engine.err.log'), (Join-Path $dir 'data\engine.out.log'))) {
    if (Test-Path $f) { Write-Host "--- $f"; Get-Content $f -Tail 40 | ForEach-Object { Write-Host $_ } }
  }
  throw "the press brought an engine up and nothing published a session at $session, so the shell had nothing to ask (exit $code): $text"
}
$s = Get-Content $session -Raw | ConvertFrom-Json
if (-not $s.endpoint -or -not $s.token) {
  throw "the session at $session has no endpoint or token: $($s | ConvertTo-Json -Compress)"
}
Write-Host ("session: " + $s.endpoint + " (the file the shell reads)")
"pill: the press started the engine through Continuum.bat and the shell saw it answer" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
