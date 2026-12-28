$ErrorActionPreference = 'Stop'
$src = 'native/metro/main.cpp'
$backup = Join-Path $env:RUNNER_TEMP 'main.cpp.orig'
Copy-Item $src $backup -Force
$flipped = $false
try {
  $text = Get-Content $src -Raw
  $needle = '{"word in the margin waits", {1, 3}, {0, 90}, 100 * kFourth, {}, -1, {"a"}}'
  if (-not $text.Contains($needle)) { throw 'the commit self-test case this check flips is not in main.cpp, so the failure path cannot be proved' }
  $text = $text.Replace($needle, '{"word in the margin waits", {1, 3}, {0, 90}, 100 * kFourth, {}, -1, {"zzz"}}')
  Set-Content -Path $src -Value $text -NoNewline
  $flipped = $true
  cmake --build build-metro --config Release | Out-Host
  if ($LASTEXITCODE -ne 0) { throw "rebuilding metro with the flipped case failed ($LASTEXITCODE)" }
  $exe = Get-ChildItem -Recurse build-metro -Filter 'metro.exe' | Select-Object -First 1
  $said = (& $exe.FullName --self-test) 2>&1 | Out-String
  $code = $LASTEXITCODE
  Write-Host "self-test with one wrong expectation: exit $code"
  Write-Host $said
  if ($code -eq 0) { throw 'the self-test exited 0 with a wrong expectation, so passing it means nothing' }
  if ($said -match 'self-test ok') { throw "the self-test printed 'self-test ok' while failing, so the step's check would pass on a broken build" }
  Write-Host 'self-test: it fails when it should, and prints no self-test ok'
  "self-test: one flipped expectation exits $code and prints no 'self-test ok'" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
} finally {
  if ($flipped) {
    Copy-Item $backup $src -Force
    # Copy-Item keeps the backup's timestamp, which is older than the object cmake
    # built from the flipped source - so make would see nothing to do and the flipped
    # binary would be the one left behind. The file is touched so the rebuild happens.
    (Get-Item $src).LastWriteTime = Get-Date
    cmake --build build-metro --config Release | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "restoring and rebuilding metro failed ($LASTEXITCODE), so the binary is not the real one" }
    $again = Get-ChildItem -Recurse build-metro -Filter 'metro.exe' | Select-Object -First 1
    $said2 = (& $again.FullName --self-test) 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0 -or $said2 -notmatch 'self-test ok') { throw "the restored binary does not pass its own self-test: $said2" }
    Write-Host 'self-test: the real binary is back and passes'
  }
}
