$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$data = Join-Path $app 'data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
$env:CONTINUUM_DATA_DIR         = $data
$env:CONTINUUM_API_SESSION_PATH = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR    = Join-Path $data 'secrets'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$env:CONTINUUM_SCULTA = Join-Path (Resolve-Path '.').Path 'package\sculta\sculta.exe'
if (-not (Test-Path $env:CONTINUUM_SCULTA)) { $env:CONTINUUM_SCULTA = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'sculta\sculta.exe' }
$dwg2dxf = Join-Path $app 'dwg\dwg2dxf.exe'
if (-not (Test-Path $dwg2dxf)) { throw "CHAIN FAILED at the converter link: the payload carries no dwg2dxf.exe, so a DWG cannot be read at all" }
$env:PATH = (Split-Path $dwg2dxf -Parent) + ';' + $env:PATH
$env:DWG2DXF = $dwg2dxf
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$engine = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app `
  -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'chain-engine.out') `
  -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'chain-engine.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $engine.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) {
  Write-Host '--- engine stderr ---'
  Get-Content (Join-Path $env:RUNNER_TEMP 'chain-engine.err') -ErrorAction SilentlyContinue | Write-Host
  throw "CHAIN FAILED at the engine link: it published no session.json"
}
$env:PROTO_SESSION = $session
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

# One file per version band, the same manifest the gate uses, so the chain is proved
# on the versions he owns rather than on whichever one was handy.
$manifest = Get-Content ci/drawings/manifest.json -Raw | ConvertFrom-Json
$files = @()
$work = Join-Path $env:RUNNER_TEMP 'chain-drawings'
New-Item -ItemType Directory -Force -Path $work | Out-Null
foreach ($case in $manifest.cases) {
  # A case can say it is not asked of the chain. The DXF plan is one: dwg.inspect on a
  # DXF goes to the Revit route and refuses without Revit, which is a fact about that
  # route, not about the reader, and the chain is about opening a DWG from a message.
  if ($case.chain -eq $false) { continue }
  if ($case.path) {
    # A file the repository owns: used where it is, and checked against the manifest
    # the same way a downloaded one is.
    $target = (Resolve-Path $case.path).Path
  } else {
    # The source key is 'libredwg-test-data': quoted, because PowerShell reads an
    # unquoted hyphen as an operator and the step died at 'Unexpected token -test'
    # before it ever reached the engine.
    $target = Join-Path $work $case.file
    if (-not (Test-Path $target)) {
      curl.exe -sSL -o $target ($manifest.sources.'libredwg-test-data'.base + $case.file)
      if ($LASTEXITCODE -ne 0) { throw "the drawing $($case.file) could not be fetched" }
    }
  }
  $got = (Get-FileHash $target -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $case.sha256) { throw "$($case.file) hashes to $got, and the manifest pins $($case.sha256)" }
  $files += $target
}
Write-Host ("chain: {0} drawing(s), {1} to {2}" -f $files.Count, $files[0], $files[-1])

& (Join-Path $app 'py\python.exe') .github/scripts/chain_proof.py --session $session --drawings @files --stub
$chain = $LASTEXITCODE
if (-not $engine.HasExited) { Stop-Process -Id $engine.Id -Force -ErrorAction SilentlyContinue }
if ($chain -ne 0) {
  throw "CHAIN FAILED for build $env:CONTINUUM_VERSION: the line above names the link that broke."
}
"CHAIN PASSED: a message opened every drawing in ci/drawings/manifest.json, the tool read it through the libre route with geometry, and the page route answered with walls" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
