$ErrorActionPreference = 'Stop'
$app    = (Resolve-Path 'package').Path
$data   = Join-Path $env:RUNNER_TEMP 'offline-data'
$models = Join-Path $data 'models'
New-Item -ItemType Directory -Force -Path $models | Out-Null
$bytes  = 1107409472
$sha    = 'b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897'
$cached = 'C:\qwen\Qwen3-1.7B-Q4_K_M.gguf'
$weights = Join-Path $models 'Qwen3-1.7B-Q4_K_M.gguf'
if (-not (Test-Path $cached) -or (Get-Item $cached).Length -ne $bytes) {
  New-Item -ItemType Directory -Force -Path 'C:\qwen' | Out-Null
  curl.exe -sSL -o $cached 'https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf'
  if ($LASTEXITCODE -ne 0) { throw 'the weights could not be fetched for the offline proof' }
}
$got = (Get-FileHash $cached -Algorithm SHA256).Hash.ToLower()
if ($got -ne $sha) { throw "the weights hash to $got, and the manifest pins $sha" }
Copy-Item $cached $weights -Force
$server = Join-Path $app 'llama\b13269\llama-server.exe'
if (-not (Test-Path $server)) {
  $payloadRoot   = Join-Path $app 'llama\b13269'
  $installedRoot = Join-Path (Join-Path $env:LOCALAPPDATA 'Continuum') 'llama\b13269'
  throw ("OFFLINE FAILED at the runtime link: the payload carries no llama-server.exe" +
    "`n  looked in:     $payloadRoot  (exists: $(Test-Path $payloadRoot))" +
    "`n  installed copy: $installedRoot  (exists: $(Test-Path $installedRoot))" +
    "`n  the payload's llama folder is written by 'llama.cpp goes into the payload' and" +
    " 'The Vulkan llama.cpp build goes in beside the CPU one'. When either of those was" +
    " skipped, this step is reporting that skip, not a missing file")
}
$absent = Join-Path $env:RUNNER_TEMP 'no-llama-here'
Remove-Item $absent -Recurse -Force -ErrorAction SilentlyContinue
$env:CONTINUUM_DATA_DIR             = $data
$env:CONTINUUM_LOCAL_MODELS_DIR     = $models
$env:CONTINUUM_LOCAL_LLAMA_DIR      = $absent
$env:CONTINUUM_LOCAL_LLAMA_BINARY   = $server
$env:CONTINUUM_LOCAL_MODEL          = 'qwen3-1.7b-q4_k_m'
$env:CONTINUUM_LOCAL_ALLOW_DOWNLOAD = '0'
$env:CONTINUUM_API_SESSION_PATH     = Join-Path $data 'session.json'
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$engine = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'offline-engine.out') -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'offline-engine.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $engine.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) {
  Get-Content (Join-Path $env:RUNNER_TEMP 'offline-engine.err') -ErrorAction SilentlyContinue | Write-Host
  throw 'OFFLINE FAILED at the engine link: it published no session.json'
}
$s = Get-Content $session -Raw | ConvertFrom-Json
$headers = @{ Authorization = "Bearer $($s.token)"; 'Content-Type' = 'application/json' }
# Named on purpose, for the same reason as the attachment step: the runner has network
# and no key, so an unnamed request goes to the keyless chain and this proof would be
# measuring the roll instead of the runtime it exists to prove.
$body = @{ message = 'قل مرحبا في سطر واحد'; session_id = 'offline-local'
           model = @{ provider = 'continuum-local'; model = 'qwen3-1.7b-q4_k_m' } } | ConvertTo-Json -Compress -Depth 4
$raw = (Invoke-WebRequest -Uri "$($s.endpoint)/v1/chat" -Method Post -Headers $headers -Body $body -TimeoutSec 900 -UseBasicParsing).Content
$events = @()
foreach ($line in ($raw -split "`n")) {
  $t = $line.Trim()
  if (-not $t.StartsWith('data:')) { continue }
  $j = $t.Substring(5).Trim()
  if (-not $j) { continue }
  try { $events += ($j | ConvertFrom-Json) } catch { }
}
$done = $events | Where-Object { $_.event -eq 'done' } | Select-Object -Last 1
$err  = $events | Where-Object { $_.event -eq 'error' } | Select-Object -Last 1
if ($err) { throw ('OFFLINE FAILED at the answer link: the engine answered with an error event: ' + ($err | ConvertTo-Json -Compress)) }
if (-not $done) { throw 'OFFLINE FAILED at the answer link: the stream ended without a done event' }
$text = [string]$done.text
Write-Host ("local model: provider {0}, model {1}, {2} characters" -f $done.provider, $done.model, $text.Length)
Write-Host ("it said: " + $text.Trim())
if ($done.provider -ne 'continuum-local') { throw ("OFFLINE FAILED at the answer link: the reply came from '" + $done.provider + "', not from the local model") }
if ($text.Trim().Length -eq 0) { throw 'OFFLINE FAILED at the answer link: the local model answered with nothing' }
$proc = Get-Process llama-server -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $proc) { throw 'OFFLINE FAILED at the runtime link: no llama-server process was running' }
$running = $proc.Path
Write-Host ("llama-server running from: " + $running)
if ($running -ne $server) { throw ("OFFLINE FAILED at the runtime link: llama-server ran from '" + $running + "', not from the payload at '" + $server + "'") }
$runtime = Join-Path $data 'runtime'
if (Test-Path $runtime) {
  $left = Get-ChildItem $runtime -File -ErrorAction SilentlyContinue
  if ($left) { throw ('OFFLINE FAILED at the download link: the runtime folder holds ' + ($left.Name -join ', ') + ', and nothing was supposed to be fetched') }
}
Stop-Process -Id $engine.Id -Force -ErrorAction SilentlyContinue
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
("offline: the local model answered from the payload's llama.cpp with downloads switched off - provider {0}, {1} characters" -f $done.provider, $text.Length) | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
