$ErrorActionPreference = 'Stop'
$built = (Resolve-Path "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe").Path
if (-not (Test-Path $built)) { throw "no shell at $built" }
$scratch = Join-Path $env:RUNNER_TEMP ("storage-frame-" + [guid]::NewGuid().ToString('N'))
$app = Join-Path $scratch 'app'
$data = Join-Path $app 'data'
New-Item -ItemType Directory -Force -Path (Join-Path $app 'shell'), (Join-Path $app 'models'),
  $data, (Join-Path $data 'secrets') | Out-Null
Copy-Item $built (Join-Path $app 'shell\continuum-ui.exe') -Force
foreach ($f in @('launcher.ps1','version.txt','update.ps1')) {
  Set-Content -Path (Join-Path $app $f) -Value "install file: $f" -Encoding utf8NoBOM
}
Set-Content -Path (Join-Path $app 'models\metro_fp16.onnx') -Value 'model' -Encoding utf8NoBOM
foreach ($f in @('prefs.json','engine.out.log')) {
  Set-Content -Path (Join-Path $data $f) -Value '{"voice_lang":"ar"}' -Encoding utf8NoBOM
}
Set-Content -Path (Join-Path $data 'secrets\provider.key') -Value 'key' -Encoding utf8NoBOM
$exe = Join-Path $app 'shell\continuum-ui.exe'
$env:PROTO_SESSION = (Join-Path $data 'session.json')
$env:PROTO_PREFS = (Join-Path $data 'prefs.json')
$env:PROTO_INSTALL = $app
$env:PROTO_WIPE_ARMED = '1'
python -m pip install --quiet pillow
New-Item -ItemType Directory -Force -Path out | Out-Null

function Shoot([string]$name) {
  $started = Get-Date
  python .github/scripts/screen7_shot.py $exe 7
  if ($LASTEXITCODE -ne 0) { throw "no window was found to photograph for $name (exit $LASTEXITCODE)" }
  $shot = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'settings-window.png' |
            Where-Object { $_.LastWriteTime -gt $started } | Sort-Object LastWriteTime | Select-Object -Last 1)
  if ($shot.Count -eq 0) { throw "no picture was written for $name" }
  if ($shot[0].Length -lt 20000) { throw ("{0} is only {1} bytes, which is a blank frame" -f $name, $shot[0].Length) }
  Copy-Item $shot[0].FullName (Join-Path 'out' $name) -Force
  Write-Host ("shot: {0} {1} bytes" -f $name, $shot[0].Length)
}

# 1: the card before the press - wipe armed, the list of what would go.
$env:PROTO_STORAGE_LIST = '1'
Shoot 'storage-list-before.png'
Remove-Item Env:PROTO_STORAGE_LIST -ErrorAction SilentlyContinue

# 2: a real wipe on the scratch copy, so the second picture is a result and not a plan.
# PROTO_WIPE only runs inside the selftest path: without this the app opens its window
# and never returns, and the step hangs instead of failing.
$env:PROTO_SELFTEST = '1'
$env:PROTO_WIPE = '1'
# The product writes the result list, in its own language: a header typed into this
# script would be English inside an Arabic card, and that is exactly what the first
# pair of pictures showed.
$resultFile = Join-Path $env:RUNNER_TEMP 'wipe-result.txt'
$env:PROTO_WIPE_RESULT_FILE = $resultFile
$wipeOut = (& $exe 2>&1 | Out-String)
Remove-Item Env:PROTO_WIPE -ErrorAction SilentlyContinue
Remove-Item Env:PROTO_WIPE_RESULT_FILE -ErrorAction SilentlyContinue
Remove-Item Env:PROTO_SELFTEST -ErrorAction SilentlyContinue
$removed = @($wipeOut -split "`n" | Where-Object { $_ -match 'WIPE removed: ' } | ForEach-Object { $_ -replace '.*WIPE removed: ', '' })
$left = @($wipeOut -split "`n" | Where-Object { $_ -match 'WIPE left: ' } | ForEach-Object { $_ -replace '.*WIPE left: ', '' })
Write-Host ("wipe for the picture: {0} removed, {1} left" -f $removed.Count, $left.Count)
if ($removed.Count -eq 0) { throw "the wipe for the picture removed nothing, so the second frame would be a lie: $wipeOut" }
if (-not (Test-Path $resultFile)) { throw "the wipe wrote no result list, so the second frame has nothing to show: $wipeOut" }
Write-Host ("result list: {0} lines, written by the product" -f (@(Get-Content $resultFile).Count))
$env:PROTO_STORAGE_LIST_FILE = $resultFile
Shoot 'storage-list-after.png'
"storage frames: the card with the wipe armed and its list open, before and after a real wipe" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
