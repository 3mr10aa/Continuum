$ErrorActionPreference = 'Stop'
$build  = 'b13269'
$asset  = 'llama-b13269-bin-win-cpu-x64.zip'
$bytes  = 27236400
$sha    = 'a3e2427a5b3ad338328836e5a1567b3b93a0ac03a80551a3dc129255c45e5a8a'
$url    = "https://github.com/ggml-org/llama.cpp/releases/download/$build/$asset"
$pinned = [ordered]@{
  'LICENSE-LLVM-OpenMP'      = 'fdad1758a9e1f9d5a81e18879b3406772115edc92c24bfa36b70c654f325e8e4'
  'ggml-base.dll'            = '52c081d6a89f931a348460e50f4bedf8570be924e9d4e588ad87b2d3508773a9'
  'ggml-cpu-alderlake.dll'   = '43b7ea0c30547c1c210854ef412daf3aaa7267face8b0492d811c3fee93c0534'
  'ggml-cpu-cannonlake.dll'  = '17bb3ce55e8005987cb7e4de6561820b41a4fc5e7a2159cdd5865b3ab85aca21'
  'ggml-cpu-cascadelake.dll' = '5195e64f46387f209e29b7ddfcaa149a494607d938955be8fbd104c9bc76fa60'
  'ggml-cpu-cooperlake.dll'  = '85dda285afcae3f78dd859cc3106f12c3742589de6307b594d0062975cf85154'
  'ggml-cpu-haswell.dll'     = 'ccdea2da69b3235f1cfecce9fca2c4c4a64f3059ac3a5b6757a99335c2ff8587'
  'ggml-cpu-icelake.dll'     = 'f3bb8b6967a8992040e2da4bfe43e2e1495bb48a93c27d6a029a958b08cce9bd'
  'ggml-cpu-ivybridge.dll'   = '27157ef5465bae682dc40a58ff1997e4351acc514fba45234b5c3836c15e9e71'
  'ggml-cpu-piledriver.dll'  = '292885e64e26692547d035cae97e9df8a1934aedc001717c1a71d9940ba58b5e'
  'ggml-cpu-sandybridge.dll' = 'c6312d1367254cd40840b45f60f2f756ba363e4f96e7a2474cc2cd0a9dfe2f72'
  'ggml-cpu-sapphirerapids.dll' = 'e282207f0579a4e1e480cc9eaf243401ab76cf3d62ad063cdd7a8653ad7a36e8'
  'ggml-cpu-skylakex.dll'    = '47aabe3ed1711c04ffdea847b39eee46c640cffc8e5d01c93420c32e17d66b19'
  'ggml-cpu-sse42.dll'       = '224a597aac77c01030e376c9b54b510e0029b2afefdac283558857e227bed927'
  'ggml-cpu-x64.dll'         = '278544c27b41c72d9e99a9e78382c12f64d9dd2cb71b80b6941537a26158fccd'
  'ggml-cpu-zen4.dll'        = '42614f9ca59f1287a98c2256d7da7d6ca983a023be3ed97400339a7cec95e9bb'
  'ggml.dll'                 = '67f692655a1cf592b78b918ce1b0e0e08107bd312ad12ca1e41b2d031d2bc0ce'
  'libomp.dll'               = '1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40'
  'llama-common.dll'         = 'b87c1153f88bb765fdda6072859f75473a5b46672d251d827b664c8f99c73c72'
  'llama-server-impl.dll'    = '3a4d8013e4ec3defc9f9ef171ebf72e9b1485d58decdc96961105c48e6b27677'
  'llama-server.exe'         = '51c54d87c7daa1a74fb5a4704ff1ce0b8f11f964f49e41b8df97e7c8e337e68c'
  'llama.dll'                = 'e534d64505f4019084d5547e4285fae90a071112b009fc6bf776437458e5af69'
  'mtmd.dll'                 = 'e5fb2a44c7a8d3f2b7dea2fb278d0139b38fa3b02da9af953ace01b20551821a'
}
$work = 'C:\llama'
$zip = Join-Path $work $asset
if (-not (Test-Path $zip) -or (Get-Item $zip).Length -ne $bytes) {
  New-Item -ItemType Directory -Force -Path $work | Out-Null
  curl.exe -sSL -o $zip $url
  if ($LASTEXITCODE -ne 0) { throw "llama.cpp $build could not be fetched from $url" }
}
$got = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
if ($got -ne $sha) { throw "the llama.cpp archive hashes to $got, and the pin is $sha" }
$staging = Join-Path $env:RUNNER_TEMP 'llama-payload'
Remove-Item $staging -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -Path $zip -DestinationPath $staging -Force
$dest = "package/llama/$build"
Remove-Item $dest -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $dest | Out-Null
$lines = @("llama.cpp $build - llama-server for Windows x64, CPU build",
           "downloaded from $url",
           "archive $asset, $bytes bytes, sha256 $sha",
           "licence MIT (llama.cpp, ggml-org/llama.cpp LICENSE); libomp.dll is LLVM, Apache-2.0 WITH LLVM-exception",
           "",
           "file sha256 bytes")
$total = 0
foreach ($name in $pinned.Keys) {
  $src = Get-ChildItem -Path $staging -Recurse -Filter $name | Select-Object -First 1
  if (-not $src) { throw "the llama.cpp archive carries no $name, which the payload needs" }
  $hash = (Get-FileHash $src.FullName -Algorithm SHA256).Hash.ToLower()
  if ($hash -ne $pinned[$name]) { throw "$name hashes to $hash, and the payload pins $($pinned[$name])" }
  Copy-Item $src.FullName (Join-Path $dest $name) -Force
  $size = (Get-Item (Join-Path $dest $name)).Length
  $total += $size
  $lines += ("{0} {1} {2}" -f $name, $hash, $size)
}
$lines += ("", "total $total bytes in $($pinned.Count) files")
$lines -join "`n" | Out-File -FilePath (Join-Path $dest 'PROVENANCE.txt') -Encoding utf8NoBOM
$server = Join-Path $dest 'llama-server.exe'
if (-not (Test-Path $server)) { throw "the payload carries no llama-server.exe, so the local model has no runtime" }
Write-Host ("llama.cpp: {0} files, {1} bytes, llama-server.exe present" -f $pinned.Count, $total)
# The binary runs here before it is trusted to run there. A missing DLL on Windows is
# not a message, it is an exit code: 0xC0000135, the loader refusing to start the
# process at all. So the check is that the process started and said something - not
# that it liked the flag it was given, which is a different question and not this one.
$said = & $server --version 2>&1
$code = $LASTEXITCODE
$out = ($said | Out-String).Trim()
Write-Host $out
if ($code -eq -1073741515 -or $code -eq 3221225781) {
  throw "llama-server.exe could not load its DLLs (exit $code): the payload is missing one"
}
if (-not $out) { throw "llama-server.exe printed nothing (exit $code), so it did not really run" }
"llama.cpp: $build llama-server ships in the payload, $($pinned.Count) files, $total bytes, and runs" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
