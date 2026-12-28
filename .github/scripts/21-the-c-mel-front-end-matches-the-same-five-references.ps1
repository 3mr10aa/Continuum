$ErrorActionPreference = 'Stop'
# Its own build directory, and not build-metro: the decoder step below configures
# build-metro with -A x64 and a METRO_ORT_ROOT, and CMake refuses to reuse a cache
# whose platform it did not set. Two configurations, two directories.
cmake -S native/metro -B build-mel-port -DCMAKE_BUILD_TYPE=Release | Out-Host
if ($LASTEXITCODE -ne 0) { throw "cmake configure failed for native/metro" }
cmake --build build-mel-port --config Release | Out-Host
if ($LASTEXITCODE -ne 0) { throw "the metro front end did not build" }
$exe = 'build-mel-port/metro_mel.exe'
if (-not (Test-Path $exe)) { $exe = 'build-mel-port/Release/metro_mel.exe' }
if (-not (Test-Path $exe)) { throw "no metro_mel.exe after the build" }
New-Item -ItemType Directory -Force -Path mel-port | Out-Null
foreach ($w in Get-ChildItem native/metro/references -Filter 'audio-*.wav') {
  & $exe $w.FullName (Join-Path 'mel-port' ($w.BaseName + '.npy'))
  if ($LASTEXITCODE -ne 0) { throw "the C++ front end failed on $($w.Name)" }
}
python native/metro/references/check_mel.py --got mel-port
