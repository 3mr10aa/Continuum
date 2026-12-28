$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
# The weights go where the app puts a model it downloaded: {app}\data\models, and the
# data directory is the install's own. Both matter, and the first run of this step got
# it wrong: the engine finds the runtime the installer shipped by walking up from the
# models directory (models_dir.parent.parent\llama\<build>), so a models directory
# outside the install makes the shipped runtime invisible and the engine answers from
# a keyless provider instead. Measured on 43488432: provider free.ai, model qwen25-vl.
$models = Join-Path $dir 'data\models'
New-Item -ItemType Directory -Force -Path $models | Out-Null
$bytes = 1107409472
$sha = 'b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897'
$cached = 'C:\qwen\Qwen3-1.7B-Q4_K_M.gguf'
if (-not (Test-Path $cached) -or (Get-Item $cached).Length -ne $bytes) {
  New-Item -ItemType Directory -Force -Path 'C:\qwen' | Out-Null
  curl.exe -sSL -o $cached 'https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf'
  if ($LASTEXITCODE -ne 0) { throw "the weights could not be fetched for the upgraded install's answer" }
}
$got = (Get-FileHash $cached -Algorithm SHA256).Hash.ToLower()
if ($got -ne $sha) { throw "the weights hash to $got, and the manifest pins $sha" }
Copy-Item $cached (Join-Path $models 'Qwen3-1.7B-Q4_K_M.gguf') -Force
$runtime = Join-Path $dir 'llama\b13269\llama-server.exe'
if (-not (Test-Path $runtime)) { throw 'the upgraded install carries no llama-server.exe' }
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
# The only two things set: the folder the engine's own lookup would use is pointed at
# nothing, so the runtime it starts can only be the one inside the install, and
# downloads are off so any fetch raises instead of arriving quietly.
$absent = Join-Path $env:RUNNER_TEMP 'no-llama-here'
Remove-Item $absent -Recurse -Force -ErrorAction SilentlyContinue
$env:CONTINUUM_LOCAL_LLAMA_DIR = $absent
Remove-Item Env:CONTINUUM_LOCAL_LLAMA_BINARY -ErrorAction SilentlyContinue
$env:CONTINUUM_LOCAL_MODEL = 'qwen3-1.7b-q4_k_m'
$env:CONTINUUM_LOCAL_ALLOW_DOWNLOAD = '0'
$session = Join-Path $dir 'data\session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$engine = Start-Process -FilePath (Join-Path $dir 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $dir -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'upgraded-offline.out') -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'upgraded-offline.err')
$deadline = (Get-Date).AddSeconds(120)
while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $engine.HasExited) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $session)) {
  Get-Content (Join-Path $env:RUNNER_TEMP 'upgraded-offline.err') -ErrorAction SilentlyContinue | Write-Host
  throw 'the upgraded install engine published no session.json'
}
$s = Get-Content $session -Raw | ConvertFrom-Json
$headers = @{ Authorization = "Bearer $($s.token)"; 'Content-Type' = 'application/json' }
$body = @{ message = 'قل مرحبا في سطر واحد'; session_id = 'upgraded-offline' } | ConvertTo-Json -Compress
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
if ($err) { throw ('the upgraded install answered with an error event: ' + ($err | ConvertTo-Json -Compress)) }
if (-not $done) { throw 'the stream from the upgraded install ended without a done event' }
$text = [string]$done.text
Write-Host ("local model on the upgraded install: provider {0}, model {1}, {2} characters" -f $done.provider, $done.model, $text.Length)
Write-Host ("it said: " + $text.Trim())
if ($done.provider -ne 'continuum-local') { throw ("the reply came from '" + $done.provider + "', not from the local model") }
if ($text.Trim().Length -eq 0) { throw 'the local model on the upgraded install answered with nothing' }
$proc = Get-Process llama-server -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $proc) { throw 'no llama-server process was running behind the upgraded install' }
Write-Host ("llama-server running from: " + $proc.Path)
if ($proc.Path -ne $runtime) { throw ("llama-server ran from '" + $proc.Path + "', not from the install folder's '" + $runtime + "'") }
$runtimeDir = Join-Path $dir 'data\runtime'
if (Test-Path $runtimeDir) {
  $left = Get-ChildItem $runtimeDir -File -ErrorAction SilentlyContinue
  if ($left) { throw ('the engine fetched a runtime into ' + $runtimeDir + ': ' + ($left.Name -join ', ')) }
}
# The same six drawing prompts the tool-choice step asks of the shipped model, asked
# here of the 1.7B that just answered. Printed, never gated: a bigger model that cannot
# choose a tool is a finding for the report, and a step that threw on it would hide
# every step after it. Nothing in this block can fail the build.
try {
  $tools = Join-Path $env:RUNNER_TEMP 'tools-1_7b.json'
  & (Join-Path $dir 'py\python.exe') -c "import json,sys; from continuum_mcp.agent.chat_tools import chat_registry, tool_specs; sys.stdout.write(json.dumps(tool_specs(chat_registry()), ensure_ascii=False))" | Out-File -FilePath $tools -Encoding utf8NoBOM
  $manifest = Get-Content ci/drawings/manifest.json -Raw | ConvertFrom-Json
  $case = $manifest.cases | Where-Object { $_.acad_version -eq 'R14' } | Select-Object -First 1
  $drawing = Join-Path $env:RUNNER_TEMP $case.file
  if (-not (Test-Path $drawing)) {
    curl.exe -sSL -o $drawing ($manifest.sources.'libredwg-test-data'.base + $case.file)
  }
  $info = ((Invoke-WebRequest -Uri "$($s.endpoint)/v1/local" -Headers $headers -UseBasicParsing -TimeoutSec 10).Content | ConvertFrom-Json).local
  if (-not $info.base_url) {
    Write-Host ("1.7B draws: the engine names no local server, so the six draws were not measured (state '" + $info.state + "')")
  } else {
    Write-Host ("1.7B draws: asking " + $info.model + " at " + $info.base_url + " the same six drawing prompts - printed, not gated")
    & (Join-Path $dir 'py\python.exe') .github/scripts/model_choice.py --base-url $info.base_url --model $info.model --tools $tools --drawing $drawing --tool-choice auto
    Write-Host ("1.7B draws: exit " + $LASTEXITCODE + " - printed as a finding; this block does not fail the build")
  }
} catch { Write-Host ("1.7B draws: not measured - " + $_.Exception.Message) }
# The runner exits a step with the last native command's code, so a measurement that
# is printed rather than gated still turned this step red on 26 December: model_choice
# exited 1, try/catch caught nothing because no exception was raised, and the step's
# own verdict was thrown away. A try/catch guards exceptions, not exit codes.
$global:LASTEXITCODE = 0
Stop-Process -Id $engine.Id -Force -ErrorAction SilentlyContinue
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
"upgrade: the local model answered from the upgraded install's own llama-server, with downloads off and nothing fetched - provider $($done.provider), $($text.Length) characters" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
