$ErrorActionPreference = 'Stop'
# The clear is the one control that deletes with no way back, and until this step
# nothing drove it: it compiled, it shipped, and no run had ever watched it work. What
# it has to be is narrow - the settings, the session, the key store, the logs, the
# update state and the cache - and the two failures it has to be caught in are the ones
# it was built with: taking the install folder as well (one running exe, no program),
# and refusing to run at all unless a provider already holds a key (so on a clean
# machine it does nothing, and after a clear it can never run again).
$exe = "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe"
if (-not (Test-Path $exe)) { throw "no shell at $exe" }
$scratch = Join-Path $env:RUNNER_TEMP ("clear-" + [guid]::NewGuid().ToString('N'))
$app = Join-Path $scratch 'app'
$data = Join-Path $app 'data'
New-Item -ItemType Directory -Force -Path $data,
  (Join-Path $data 'secrets'), (Join-Path $data 'cache'),
  (Join-Path $data 'runs'), (Join-Path $data 'knowledge'),
  (Join-Path $app 'shell'), (Join-Path $app 'py'), (Join-Path $app 'models') | Out-Null
# The install, so "the program is still there afterwards" is a fact this step checks
# rather than something it assumes.
foreach ($f in @('shell\continuum-ui.exe','py\python.exe','models\metro_fp16.onnx','launcher.ps1','version.txt')) {
  Set-Content -Path (Join-Path $app $f) -Value "install file: $f" -Encoding utf8NoBOM
}
# What a clear is for.
foreach ($f in @('prefs.json','engine.out.log','engine.err.log','update-check.log','update-apply.log')) {
  Set-Content -Path (Join-Path $data $f) -Value '{"voice_lang":"ar"}' -Encoding utf8NoBOM
}
Set-Content -Path (Join-Path $data 'secrets\provider.key') -Value 'a key store a clear takes' -Encoding utf8NoBOM
Set-Content -Path (Join-Path $data 'cache\blob.bin') -Value 'cache' -Encoding utf8NoBOM
# What a clear must leave: the model registry, the person's runs and their lessons.
Set-Content -Path (Join-Path $data 'voice_models.json') -Value '{"models":[]}' -Encoding utf8NoBOM
Set-Content -Path (Join-Path $data 'runs\journal.json') -Value '{"run":"keep me"}' -Encoding utf8NoBOM
Set-Content -Path (Join-Path $data 'knowledge\index.json') -Value '{"lesson":"keep me"}' -Encoding utf8NoBOM

$sessionPath = Join-Path $data 'session.json'
function Write-Session([int]$enginePid) {
  $session = [ordered]@{
    port       = 0
    pid        = $enginePid
    version    = $env:CONTINUUM_VERSION
    token      = 'clear-proof-token'
    endpoint   = 'http://127.0.0.1:0'
    created_at = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
  }
  ($session | ConvertTo-Json) | Set-Content -Path $sessionPath -Encoding utf8NoBOM
}

function Invoke-Clear([string]$why) {
  $env:PROTO_SELFTEST = '1'
  $env:PROTO_CLEAR = '1'
  $env:PROTO_SESSION = $sessionPath
  $env:PROTO_PREFS = (Join-Path $data 'prefs.json')
  $env:PROTO_POINTER = (Join-Path $app 'data-path.txt')
  $out = (& (Resolve-Path $exe) 2>&1 | Out-String)
  $code = $LASTEXITCODE
  Write-Host "--- $why (exit $code) ---"
  Write-Host $out
  return @{ code = $code; out = $out }
}

# 1: a real process for the clear to stop, named the way the engine names itself.
$stub = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\cmd.exe') `
  -ArgumentList '/c','ping -n 120 127.0.0.1 > nul' -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 1
if ($stub.HasExited) { throw "the stub process exited before the clear could stop it" }
Write-Session $stub.Id

# 2: the clear itself.
$first = Invoke-Clear 'clear local data'
$null = $stub.WaitForExit(30000)
$stub.Refresh()
if (-not $stub.HasExited) {
  Stop-Process -Id $stub.Id -Force -ErrorAction SilentlyContinue
  throw "the clear did not stop the engine: the stub process $($stub.Id) was still running 30s later. The binary printed: $($first.out)"
}
if ($first.code -ne 0) { throw "the clear exited $($first.code): $($first.out)" }
if ($first.out -notmatch 'STORAGE clear ok:') {
  throw "the clear did not report itself: $($first.out)"
}
if ($first.out -match 'STORAGE clear refused:') {
  throw "the clear refused instead of clearing: $($first.out)"
}

# 3: what has to be gone.
$gone = @('prefs.json','session.json','engine.out.log','engine.err.log','update-check.log','update-apply.log','secrets','cache')
$stillThere = @()
foreach ($n in $gone) {
  $p = Join-Path $data $n
  if (Test-Path $p) { $stillThere += $n }
}
if ($stillThere.Count -gt 0) {
  throw ("the clear left local data behind: " + ($stillThere -join ', ') + ". The binary printed: " + $first.out)
}

# 4: what has to survive - the person's work, and the whole install.
$kept = @('voice_models.json','runs\journal.json','knowledge\index.json')
$lost = @()
foreach ($n in $kept) {
  if (-not (Test-Path (Join-Path $data $n))) { $lost += $n }
}
$install = @('shell\continuum-ui.exe','py\python.exe','models\metro_fp16.onnx','launcher.ps1','version.txt')
foreach ($n in $install) {
  if (-not (Test-Path (Join-Path $app $n))) { $lost += "install:$n" }
}
if ($lost.Count -gt 0) {
  throw ("the clear removed things it must not touch: " + ($lost -join ', ') + ". The binary printed: " + $first.out)
}
Write-Host "clear: local data gone, the models, the runs, the lessons and the install all still there"

# 5: it says what it did, not just that it did it.
foreach ($name in @('prefs.json','secrets','engine.out.log')) {
  if ($first.out -notmatch [regex]::Escape($name)) {
    throw "the clear did not name $name among what it removed: $($first.out)"
  }
}

# 6: and the program comes up clean afterwards - not as one exe with nothing behind it.
# A second run with no clear, on the folder the first one emptied, has to reach the
# window's own pages and exit 0. That is what "opens like a first run" means here.
$env:PROTO_CLEAR = $null
Remove-Item Env:PROTO_CLEAR -ErrorAction SilentlyContinue
$after = (& (Resolve-Path $exe) 2>&1 | Out-String)
$afterCode = $LASTEXITCODE
Write-Host "--- start after the clear (exit $afterCode) ---"
Write-Host $after
if ($afterCode -ne 0) { throw "the app did not start after the clear (exit $afterCode): $after" }
if ($after -notmatch 'STORAGE dir:') { throw "the app started but never reached its own storage page: $after" }
# The folder it reports after the clear holds the things the clear was told to keep,
# and none of the things it removed. That is the difference between a clear and a
# folder that still has half its files in it.
$top = ($after -split "`n" | Where-Object { $_ -match '^STORAGE top: ' }) -join ' '
foreach ($name in @('prefs.json','session.json','secrets','cache')) {
  if ($top -match [regex]::Escape($name)) { throw "the clear left $name in the folder and the app still lists it: $top" }
}
foreach ($name in @('voice_models.json','runs','knowledge')) {
  if ($top -notmatch [regex]::Escape($name)) { throw "the folder the app reports after the clear has no ${name}: $top" }
}
"clear: the local data goes, the models, the runs, the lessons and the install stay, and the app starts clean afterwards" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
# Same reason as the storage step: the exit code of this script is the last child's,
# and the assertions above are what decide whether this step passes.
exit 0
