$ErrorActionPreference = 'Stop'
# Metro is the voice engine, and the piece that did not exist is the runtime. The
# decoder half needs no weights, so it is built and its self-test run on every build
# from now on: a green here means the CTC decode is right, not that the voice path
# works. The mel front end and the model files are the other half and are not in this
# step, so nothing here may be read as an accuracy result.
$url  = 'https://www.nuget.org/api/v2/package/Microsoft.ML.OnnxRuntime/1.20.1'
$want = '9c32108e9a1c78b090a95c2a219f244dd5f067d4caf68fb0f967103f3f20839c'
$pkg  = Join-Path $env:RUNNER_TEMP 'onnxruntime.nupkg'
Invoke-WebRequest -Uri $url -OutFile $pkg -UseBasicParsing
$got = (Get-FileHash $pkg -Algorithm SHA256).Hash.ToLower()
Write-Host "onnxruntime 1.20.1: sha256 $got"
if ($got -ne $want) { throw "the onnxruntime package is not the pinned one: sha256 $got, pinned $want" }
$ort = Join-Path $env:RUNNER_TEMP 'ort'
New-Item -ItemType Directory -Force -Path $ort | Out-Null
Expand-Archive -Path $pkg -DestinationPath $ort -Force
$root = Join-Path $ort 'runtimes\win-x64\native'
Write-Host ("onnxruntime.dll: {0} bytes" -f (Get-Item (Join-Path $root 'onnxruntime.dll')).Length)
# The header lives under build/native/include in the package.
$inc = Join-Path $ort 'build\native\include'
New-Item -ItemType Directory -Force -Path (Join-Path $env:RUNNER_TEMP 'ortroot\include'), (Join-Path $env:RUNNER_TEMP 'ortroot\lib') | Out-Null
Copy-Item (Join-Path $inc 'onnxruntime_c_api.h') (Join-Path $env:RUNNER_TEMP 'ortroot\include') -Force
Copy-Item (Join-Path $root 'onnxruntime.lib') (Join-Path $env:RUNNER_TEMP 'ortroot\lib') -Force
cmake -S native/metro -B build-metro -A x64 -DMETRO_ORT_ROOT="$env:RUNNER_TEMP\ortroot"
if ($LASTEXITCODE -ne 0) { throw "the voice runtime did not configure ($LASTEXITCODE)" }
cmake --build build-metro --config Release
if ($LASTEXITCODE -ne 0) { throw "the voice runtime did not build ($LASTEXITCODE)" }
$exe = Get-ChildItem -Recurse build-metro -Filter 'metro.exe' | Select-Object -First 1
if (-not $exe) { throw "no metro.exe was produced" }
Write-Host ("metro.exe: {0} bytes at {1}" -f $exe.Length, $exe.FullName)
$said = (& $exe.FullName --self-test) 2>&1 | Out-String
$code = $LASTEXITCODE
Write-Host "metro --self-test says:"
Write-Host $said
# The exit code AND the words. A native program that returns non-zero does not throw
# in PowerShell, so a test that failed after printing its line would have passed this
# step on the text alone.
if ($code -ne 0) { throw "metro --self-test exited $code : $said" }
if ($said -notmatch 'self-test ok') { throw "the CTC decoder self-test did not pass: $said" }
"voice: the CTC decoder built against onnxruntime 1.20.1 and its self-test passed. The mel front end and the model files are not in this build, so this is not an accuracy result." | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
