# Continuum CI - does the product's DWG come back as the same drawing?
#
# One step, one job: fetch the LibreDWG build this product pins, write a DWG from the
# exporter's own DXF, read it back two ways, and compare four numbers. It fails by name
# when they disagree, because "the product writes DWG" may not be said before this ran.
#
#   pwsh -File ci/dwg-roundtrip.ps1            (run from the repository root)
#
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$root = Split-Path -Parent $PSScriptRoot
$engine = Join-Path $root "engine"

# Which interpreter. The workflow hands it the payload's own, because the exporter this
# tests is the payload's engine and the packages it needs are the ones the payload ships;
# on a developer machine, the one on PATH.
$py = if ($env:CONTINUUM_PY) { $env:CONTINUUM_PY } else { "python" }

# The checker's own failing cases first, before anything is downloaded: a checker that
# cannot fail has said nothing about the converter it is about to approve.
& $py (Join-Path $PSScriptRoot "dwg_roundtrip.py") --selftest
if ($LASTEXITCODE -ne 0) { throw "the round-trip checker cannot fail: its own selftest did not pass" }

# The pin is read from the engine's own manifest, never typed here: one place, and a
# workflow that cannot drift from the code it tests.
$pinJson = & $py -c "import json,sys; sys.path.insert(0,r'$engine'); from continuum_mcp.local_runtime import libredwg as l; print(json.dumps({'version': l.LIBREDWG_VERSION, 'release': l.LIBREDWG_RELEASE, 'asset': l.LIBREDWG_ASSETS['windows-x86_64']}))"
if ($LASTEXITCODE -ne 0) { throw "could not read the LibreDWG pin from the engine" }
$pin = $pinJson | ConvertFrom-Json

$tools = Join-Path $env:RUNNER_TEMP "libredwg"
New-Item -ItemType Directory -Force -Path $tools | Out-Null
$archive = Join-Path $env:RUNNER_TEMP $pin.asset.asset
$url = $pin.release.Replace("{version}", $pin.version).Replace("{asset}", $pin.asset.asset)

Write-Host "LibreDWG $($pin.version): $url"
Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing
$bytes = (Get-Item $archive).Length
if ($bytes -ne $pin.asset.bytes) { throw "size mismatch: got $bytes, pinned $($pin.asset.bytes)" }
$hash = (Get-FileHash -Algorithm SHA256 -Path $archive).Hash.ToLower()
if ($hash -ne $pin.asset.sha256) { throw "sha256 mismatch: got $hash, pinned $($pin.asset.sha256)" }
Write-Host "verified: $bytes bytes, sha256 $hash"

Expand-Archive -Path $archive -DestinationPath $tools -Force
foreach ($exe in @("dxf2dwg.exe", "dwgread.exe", "dwg2dxf.exe")) {
  if (-not (Get-ChildItem -Path $tools -Filter $exe -Recurse -File)) { throw "$exe is not in the archive" }
}

$env:CONTINUUM_LIBREDWG_DIR = $tools
& $py (Join-Path $PSScriptRoot "dwg_roundtrip.py") --tools $tools --work (Join-Path $env:RUNNER_TEMP "dwg-roundtrip")
$code = $LASTEXITCODE
Write-Host "dwg round trip exited $code"
exit $code
