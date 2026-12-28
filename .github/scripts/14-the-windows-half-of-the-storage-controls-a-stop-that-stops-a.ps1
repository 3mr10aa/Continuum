$ErrorActionPreference = 'Stop'
# The shell lane proved stop-the-engine and move-the-data-folder on Linux, and the
# Windows half - tasklist and taskkill - compiles but has never run, because its box is
# Linux. His machine is Windows, and a stop that does not stop makes the move and the
# clear both lie. So it is proved here, against the binary this run just built,
# in a scratch folder it never leaves.
#
# It cannot pass by being skipped: if the binary does not answer these flags the run is
# red, because a skipped Windows proof is the thing that let a broken update path reach
# him tonight.
$exe = "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe"
if (-not (Test-Path $exe)) { throw "no shell at $exe" }
$scratch = Join-Path $env:RUNNER_TEMP ("storage-" + [guid]::NewGuid().ToString('N'))
$app = Join-Path $scratch 'app'
$dest = Join-Path $scratch 'moved'
New-Item -ItemType Directory -Force -Path (Join-Path $app 'data'), $dest | Out-Null
# Something with a known hash to move, so "the copy is present" is a byte comparison
# and not a file count.
$marker = Join-Path $app 'data\storage-proof.txt'
$markerText = "a file the move has to carry, byte for byte: $([guid]::NewGuid())"
[System.IO.File]::WriteAllText($marker, $markerText, [System.Text.UTF8Encoding]::new($false))
$markerHash = (Get-FileHash $marker -Algorithm SHA256).Hash

function Write-Session([int]$enginePid) {
  $session = [ordered]@{
    port       = 0
    pid        = $enginePid
    version    = $env:CONTINUUM_VERSION
    token      = 'storage-proof-token'
    endpoint   = 'http://127.0.0.1:0'
    created_at = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
  }
  ($session | ConvertTo-Json) | Set-Content -Path (Join-Path $app 'data\session.json') -Encoding utf8NoBOM
}

function Invoke-Selftest([string]$why) {
  $env:PROTO_SELFTEST = '1'
  $env:PROTO_MOVE_TO = $dest
  # Where the scratch folder is. Without this the binary resolves its data folder the
  # way a real install does - %LOCALAPPDATA%\Continuum\data - which on a runner does
  # not exist: the move then has no source to copy and the stop has no pid to stop, so
  # the proof fails on the environment rather than on the product. The step never set
  # this, and its first run failed for exactly that reason.
  $env:PROTO_SESSION = (Join-Path $app 'data\session.json')
  $env:PROTO_PREFS = (Join-Path $app 'data\prefs.json')
  # The pointer the shell writes goes beside its own exe by default, which here is the
  # build tree - outside this step's scratch folder. PROTO_POINTER is the override the
  # shell provides for exactly this, so the run touches nothing it does not own and the
  # assertion reads the same file the shell wrote.
  $env:PROTO_POINTER = (Join-Path $app 'data-path.txt')
  $out = (& (Resolve-Path $exe) 2>&1 | Out-String)
  $code = $LASTEXITCODE
  Write-Host "--- $why (exit $code) ---"
  Write-Host $out
  return @{ code = $code; out = $out }
}

# 1 and 2: a stub process, and a session.json shaped the way the engine writes it.
$stub = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\cmd.exe') `
  -ArgumentList '/c','ping -n 120 127.0.0.1 > nul' -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 1
if ($stub.HasExited) { throw "the stub process exited before it could be stopped" }
Write-Session $stub.Id

# 3 and 4: the run, then the three things that have to be true afterwards.
$first = Invoke-Selftest 'stop and move'
$null = $stub.WaitForExit(30000)
$stub.Refresh()
if (-not $stub.HasExited) {
  Stop-Process -Id $stub.Id -Force -ErrorAction SilentlyContinue
  throw "the stop did not stop: the stub process $($stub.Id) was still running 30s later. The binary printed: $($first.out)"
}
if ($first.code -ne 0) { throw "the storage selftest exited $($first.code): $($first.out)" }
# The exit code alone is not enough: the selftest printed its result and exited 0 for
# every outcome until it was taught otherwise, so the printed line is the fact.
if ($first.out -notmatch 'STORAGE move ok:') { throw "the move did not report itself as done: $($first.out)" }
if ($first.out -match 'STORAGE move failed:') { throw "the move failed: $($first.out)" }
$movedMarker = Join-Path $dest 'storage-proof.txt'
if (-not (Test-Path $movedMarker)) { throw "the move copied nothing: no storage-proof.txt under $dest. The binary printed: $($first.out)" }
$movedHash = (Get-FileHash $movedMarker -Algorithm SHA256).Hash
if ($movedHash -ne $markerHash) { throw "the moved copy is not byte-identical: $movedHash vs $markerHash" }
# The pointer that makes the move survive a restart, by its real name now: data-path.txt
# beside the install, first line the new folder. That is the file the launcher reads to
# decide where data lives, so this asserts the contract between the two of them rather
# than the existence of some file.
$pointer = Join-Path $app 'data-path.txt'
if (-not (Test-Path -Path $pointer -PathType Leaf)) {
  $files = @(Get-ChildItem $app -File -Force | ForEach-Object { $_.Name }) -join ', '
  throw "the move wrote no data-path.txt beside the install; the install root holds: $files. The binary printed: $($first.out)"
}
$named = (Get-Content -Path $pointer -TotalCount 1).Trim()
if ($named -ne $dest) { throw "data-path.txt names '$named', not the folder the data was moved to, $dest" }
Write-Host ("storage: stopped pid {0}, moved the data folder to {1}, data-path.txt names it" -f $stub.Id, $dest)

# 5: a stop that did not happen must not be reported as a stop. The pid is one that has
# already exited, so nothing can be stopped, and a success here would be the lie this
# step exists to catch.
$dead = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\cmd.exe') -ArgumentList '/c','exit 0' -PassThru -WindowStyle Hidden
$null = $dead.WaitForExit(10000)
# The first run moved the data folder away, so a second run would fail for want of a
# data folder and the non-zero exit would mean nothing. Put one back - in the install
# root and in the folder the pointer names, so whichever the binary resolves, the
# session is there - and the only thing left that can fail the run is a stop it
# cannot perform.
New-Item -ItemType Directory -Force -Path (Join-Path $app 'data'), (Join-Path $dest 'data') | Out-Null
Write-Session $dead.Id
Copy-Item (Join-Path $app 'data\session.json') (Join-Path $dest 'data\session.json') -Force
$second = Invoke-Selftest 'stop that cannot happen'
if ($second.code -eq 0) {
  throw "the binary reported success when the engine pid was already dead - a stop that did not happen must not exit 0. It printed: $($second.out)"
}
# And it has to say it refused, not merely exit non-zero for some other reason.
if ($second.out -match 'STORAGE move ok:') {
  throw "a move reported success with a dead engine pid: $($second.out)"
}
if ($second.out -notmatch 'STORAGE move failed:') {
  throw "the move did not report the refusal that failed it: $($second.out)"
}
Write-Host "storage: a stop that could not happen exited $($second.code), which is the honest answer"
"storage: the Windows stop-and-move path is proved - a real process stopped, the data folder moved byte for byte, the pointer names it, and a stop that cannot happen fails" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
# The step's own exit code is the last native process's, and the last one here is the
# run that was supposed to fail. Without this the step goes red on a correct product:
# every assertion above passed, and then pwsh reported exit 1 from the child.
exit 0
