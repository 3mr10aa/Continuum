$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$exe = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $exe)) { throw "no shell at $exe, so the frame has nothing to photograph" }
$data = Join-Path $env:RUNNER_TEMP 'attach-data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
$env:CONTINUUM_DATA_DIR             = $data
$env:CONTINUUM_API_SESSION_PATH     = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$dwg2dxf = Join-Path $app 'dwg\dwg2dxf.exe'
if (-not (Test-Path $dwg2dxf)) { throw 'ATTACHMENT FAILED at the converter link: the payload carries no dwg2dxf.exe, so a DWG cannot be read at all' }
$env:PATH = (Split-Path $dwg2dxf -Parent) + ';' + $env:PATH
$env:DWG2DXF = $dwg2dxf
$env:CONTINUUM_DWG2DXF_PATH = $dwg2dxf
Write-Host ("converter: {0}" -f $dwg2dxf)

# The product's own route, not a stub: the engine chooses, and with the 0.6B on disk it
# chooses continuum-local and starts its own server. A proof that leans on a stub is a
# proof of the stub, and a stub bug today made a real failure look like a pass.
$weights = 'C:\qwen0\Qwen3-0.6B-Q4_K_M.gguf'
if (-not (Test-Path $weights)) {
  New-Item -ItemType Directory -Force -Path 'C:\qwen0' | Out-Null
  curl.exe -sSL -o $weights 'https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q4_K_M.gguf'
  if ($LASTEXITCODE -ne 0) { throw 'ATTACHMENT FAILED at the weights link: the 0.6B could not be fetched' }
}
$models = Join-Path $data 'models'
New-Item -ItemType Directory -Force -Path $models | Out-Null
Copy-Item $weights (Join-Path $models 'Qwen3-0.6B-Q4_K_M.gguf') -Force
$server = Join-Path $app 'llama\b13269\llama-server.exe'
if (-not (Test-Path $server)) {
  $payloadRoot   = Join-Path $app 'llama\b13269'
  $installedRoot = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'llama\b13269'
  throw ("ATTACHMENT FAILED at the runtime link: the payload carries no llama-server.exe" +
    "`n  looked in:     $payloadRoot  (exists: $(Test-Path $payloadRoot))" +
    "`n  installed copy: $installedRoot  (exists: $(Test-Path $installedRoot))" +
    "`n  the payload's llama folder is written by 'llama.cpp goes into the payload' and" +
    " 'The Vulkan llama.cpp build goes in beside the CPU one'. When either of those was" +
    " skipped, this step is reporting that skip, not a missing file")
}
$env:CONTINUUM_LOCAL_MODELS_DIR     = $models
$env:CONTINUUM_LOCAL_LLAMA_BINARY   = $server
$env:CONTINUUM_LOCAL_MODEL          = 'qwen3-0.6b-q4_k_m'
$env:CONTINUUM_LOCAL_ALLOW_DOWNLOAD = '0'
Write-Host ("local route: {0} with {1}, and the request names continuum-local on purpose" -f $server, $weights)

$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$engine = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app `
  -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'attach-engine.out') `
  -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'attach-engine.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $engine.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) {
  Write-Host '--- engine stderr ---'
  Get-Content (Join-Path $env:RUNNER_TEMP 'attach-engine.err') -ErrorAction SilentlyContinue | Write-Host
  throw 'ATTACHMENT FAILED at the engine link: it published no session.json'
}

# The fixtures are the repository's own, copied to a scratch folder the proof owns.
$drawings = Join-Path $env:RUNNER_TEMP 'attach-drawings'
New-Item -ItemType Directory -Force -Path $drawings | Out-Null
Copy-Item (Join-Path $env:RUNNER_TEMP 'chain-drawings\example_r14.dwg') $drawings -ErrorAction SilentlyContinue
if (-not (Test-Path (Join-Path $drawings 'example_r14.dwg'))) {
  Copy-Item 'engine/continuum_mcp/programs/autodesk/examples/sample_plan.dxf' $drawings -Force
  throw 'ATTACHMENT FAILED at the fixture link: example_r14.dwg was not fetched by the chain step, so there is no DWG to attach'
}
Copy-Item 'engine/continuum_mcp/programs/autodesk/examples/sample_plan.dxf' $drawings -Force

$fixture = Join-Path $env:RUNNER_TEMP 'chat-attachment-fixture.json'
# The model is named on purpose. This step proves the local runtime reads a drawing
# offline, not which provider the roll picks first - that is test_local_runtime.py's
# job. The runner has network and no key, so with nothing named the keyless chain
# answers and the proof measures the routing instead of the reader.
& (Join-Path $app 'py\python.exe') .github/scripts/attachment_proof.py --session $session `
  --drawings $drawings --fixture-out $fixture `
  --model-provider continuum-local --model-name qwen3-0.6b-q4_k_m
$proof = $LASTEXITCODE
if (-not $engine.HasExited) { Stop-Process -Id $engine.Id -Force -ErrorAction SilentlyContinue }
if ($proof -ne 0) {
  # The engine's own words when the proof is red: a step that says only "it failed"
  # makes the next reader re-run the whole build to find out why.
  Write-Host '--- engine stderr ---'
  Get-Content (Join-Path $env:RUNNER_TEMP 'attach-engine.err') -ErrorAction SilentlyContinue | Select-Object -Last 40 | Write-Host
  Write-Host '--- engine stdout ---'
  Get-Content (Join-Path $env:RUNNER_TEMP 'attach-engine.out') -ErrorAction SilentlyContinue | Select-Object -Last 40 | Write-Host
  Write-Host '--- stub stderr ---'
  Get-Content (Join-Path $env:RUNNER_TEMP 'attach-stub.err') -ErrorAction SilentlyContinue | Select-Object -Last 20 | Write-Host
  throw "ATTACHMENT FAILED for build $env:CONTINUUM_VERSION: the lines above name what the engine did with each attachment."
}

# And the frame, from the app's own window, with the engine's words in it.
$env:PROTO_CHAT_FIXTURE = $fixture
$env:CHAT_SHOT_THEME = 'day'
$started = Get-Date
& (Join-Path $app 'py\python.exe') .github/scripts/chat_shot.py $exe
if ($LASTEXITCODE -ne 0) { throw 'ATTACHMENT FAILED on the frame: the chat window was not photographed' }
$shot = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'chat-window-*.png' |
          Where-Object { $_.LastWriteTime -gt $started } | Sort-Object LastWriteTime | Select-Object -Last 1)
if ($shot.Count -eq 0) { throw 'ATTACHMENT FAILED: no frame was written for the attached drawing' }
New-Item -ItemType Directory -Force -Path out | Out-Null
Copy-Item $shot[0].FullName (Join-Path 'out' 'chat-attachment.png') -Force
$exeSha = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
Write-Host ("attachment frame: chat-attachment.png {0} bytes" -f (Get-Item (Join-Path 'out' 'chat-attachment.png')).Length)
Write-Host ("attachment frame provenance: exe={0} sha256={1} run={2} job={3} theme=day fixture=the engine's own words" -f $exe, $exeSha, $env:GITHUB_RUN_ID, $env:GITHUB_JOB)
"attachment: a DWG and a DXF attached to a chat were read by the drawing reader with route and counts, a .step was set aside as unsupported_drawing, and the frame carries the engine's own words" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
