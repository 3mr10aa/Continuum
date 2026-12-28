$ErrorActionPreference = 'Stop'
$manifest = Get-Content ci/drawings/manifest.json -Raw | ConvertFrom-Json
$conv = $manifest.converter
$zip = Join-Path $env:RUNNER_TEMP 'libredwg-payload.zip'
curl.exe -sSL -o $zip $conv.url
if ($LASTEXITCODE -ne 0) { throw "the LibreDWG build could not be fetched from $($conv.url)" }
$got = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
if ($got -ne $conv.sha256) { throw "the LibreDWG archive hashes to $got, and the manifest pins $($conv.sha256)" }
$staging = Join-Path $env:RUNNER_TEMP 'libredwg-payload'
Remove-Item $staging -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -Path $zip -DestinationPath $staging -Force
$dest = 'package/dwg'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
$lines = @("LibreDWG $($conv.version) - dwg2dxf for Windows x64",
           "downloaded from $($conv.url)",
           "archive sha256 $($conv.sha256)",
           "licence $($conv.licence); source $($conv.source)",
           "",
           "file sha256 bytes")
foreach ($f in $conv.files) {
  $src = Get-ChildItem -Path $staging -Recurse -Filter $f.name | Select-Object -First 1
  if (-not $src) { throw "the LibreDWG archive carries no $($f.name), which the payload needs" }
  $hash = (Get-FileHash $src.FullName -Algorithm SHA256).Hash.ToLower()
  if ($hash -ne $f.sha256) { throw "$($f.name) hashes to $hash, and the manifest pins $($f.sha256)" }
  Copy-Item $src.FullName (Join-Path $dest $f.name) -Force
  $bytes = (Get-Item (Join-Path $dest $f.name)).Length
  $lines += ("{0} {1} {2}" -f $f.name, $hash, $bytes)
  Write-Host ("converter: {0} {1} bytes, sha256 {2}" -f $f.name, $bytes, $hash)
}
$lines -join "`n" | Out-File -FilePath (Join-Path $dest 'PROVENANCE.txt') -Encoding utf8NoBOM
# The names come from the manifest's own `converter.files`, not from a second list typed here.
# They were typed here, and the five names existed twice: a file added to the manifest would be
# copied and hashed above and then never checked, and a name edited in one place and not the
# other fails a build that is correct. COPYING, SOURCE-OFFER.txt and PROVENANCE.txt are the
# payload's own and are not the archive's list, so they stay named.
$needed = @($conv.files | ForEach-Object { "dwg/$($_.name)" }) + @('dwg/COPYING','dwg/SOURCE-OFFER.txt','dwg/PROVENANCE.txt')
foreach ($rel in $needed) {
  if (-not (Test-Path (Join-Path 'package' $rel))) { throw "the payload is missing $rel" }
}
# The hashes say the files are the ones the manifest pins. They do not say the program runs: a
# missing DLL beside the exe passes every hash check and fails the moment a person opens a DWG.
# So the program is started here, once, and its exit code is the check.
$exe = Join-Path $dest $conv.exe
$version = & $exe --version 2>&1 | Select-Object -First 1
$code = $LASTEXITCODE
if ($code -eq 0 -and (($version -join ' ') -notmatch '\d+\.\d+')) {
  # LibreDWG's dwg2dxf answers `--version` with its own name and no number. `-V` is asked next,
  # because a program that will not state a version is not a program that states the wrong one.
  $second = & $exe -V 2>&1 | Select-Object -First 1
  if ($LASTEXITCODE -eq 0 -and (($second -join ' ') -match '\d+\.\d+')) { $version = $second }
}
if ($code -ne 0) {
  throw ("the converter in the payload does not run: {0} --version exited {1} and said: {2}. The files hash to what the manifest pins, so this is the set being incomplete or the machine missing a runtime - the check exists because a hash cannot answer this." -f $conv.exe, $code, ($version -join ' '))
}
# Running is not the same as being the version the manifest pins: a converter that says 0.13.4
# while the manifest says 0.15.9622 passes a hash check on files it no longer matches and runs
# happily. The program's own words are the only place that difference is visible.
# Only a version the program states can disagree with the manifest. On 28 December this threw on
# `the converter runs, but it says 'dwg2dxf' and the manifest pins 0.15.9622` (run 52252972961,
# step 24): the program answers `--version` with its name alone, so there was no number to compare
# and the step failed on a question the binary does not answer. A stated number that differs is
# still a failure; silence is reported as silence.
$stated = ($version -join ' ').Trim()
if ($stated -match '\d+\.\d+' -and -not ($stated -match [regex]::Escape($conv.version))) {
  throw ("the converter runs, but it says '{0}' and the manifest pins {1}" -f $stated, $conv.version)
}
$said = if ($stated -match '\d+\.\d+') {
  "converter: LibreDWG {0}, {1}" -f $conv.version, $stated
} else {
  "converter: LibreDWG {0}, version not stated by the program (its own line was '{1}')" -f $conv.version, $stated
}
Write-Host $said
$said | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
"converter: LibreDWG $($conv.version) dwg2dxf ships in the payload with its licence, its source offer and its hashes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
