$ErrorActionPreference = 'Stop'
$app    = (Resolve-Path 'package').Path
$data   = Join-Path $env:RUNNER_TEMP 'ticket-data'
$work   = Join-Path $data 'workspace'
New-Item -ItemType Directory -Force -Path $work | Out-Null
$grants = Join-Path $data 'grants.json'
@{ automation = @{ project = @{ automatic = $true; surface = 'settings'; issued_by = 'settings';
                                granted_at = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz') } } } |
  ConvertTo-Json -Depth 6 | Set-Content -Path $grants -Encoding utf8NoBOM
$session = Join-Path $data 'session.json'
Remove-Item $session -Force -ErrorAction SilentlyContinue
$env:CONTINUUM_DATA_DIR             = $data
$env:CONTINUUM_API_SESSION_PATH     = $session
$env:CONTINUUM_KEY_STORE_DIR        = Join-Path $data 'secrets'
$env:CONTINUUM_GRANTS_PATH          = $grants
$env:CONTINUUM_WORKSPACE_ROOTS      = $work
$env:CONTINUUM_FILESYSTEM_MODE      = 'read_write'
$env:CONTINUUM_ALLOW_FILE_WRITES    = '1'
$env:CONTINUUM_ALLOW_PLAINTEXT_KEYS = '1'
$engine = Start-Process -FilePath (Join-Path $app 'py\python.exe') -ArgumentList '-m','continuum_mcp','--api-only' -WorkingDirectory $app -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $env:RUNNER_TEMP 'ticket-engine.out') -RedirectStandardError (Join-Path $env:RUNNER_TEMP 'ticket-engine.err')
$proof = 1
try {
  $deadline = (Get-Date).AddSeconds(120)
  while (-not (Test-Path $session) -and (Get-Date) -lt $deadline -and -not $engine.HasExited) { Start-Sleep -Seconds 2 }
  if (-not (Test-Path $session)) {
    Write-Host '--- engine stderr ---'
    Get-Content (Join-Path $env:RUNNER_TEMP 'ticket-engine.err') -ErrorAction SilentlyContinue | Write-Host
    throw 'TICKET PROOF FAILED at the engine link: it published no session.json'
  }
  $py = Join-Path $app 'py\python.exe'
  # What model.build would leave behind if it ran. Snapshotted rather than required
  # absent: the chain step may already have written it on this machine, and a file
  # that is there and unchanged is the same evidence as a file that was never made.
  $job = Join-Path $env:LOCALAPPDATA 'RevitDwgSeed\job.txt'
  # model.build, not workspace_write: workspace_write left the small model's surface on
  # 20 December, so a chat cannot reach it and the proof was failing on "there is no tool
  # called 'workspace_write'" rather than on the gate. model.build is on the surface, is
  # declared a write, and needs approval - the same case, reachable.
  # app.command's conv.new, not model.build: model.build sits behind two gates - the
  # ticket and the plan - so proving the ticket through it proves both at once and the
  # failure does not say which refused. conv.new is a write on the same surface that
  # needs the ticket and nothing else, which is the case this step is about. model.build
  # gets one line of its own below, saying its second gate is the plan.
  $writeArgs = '{"action":"conv.new"}'
  & $py .github/scripts/ticket_proof.py --session $session --workspace $work --engine (Join-Path $app 'engine') --write-tool app.command --write-args $writeArgs --no-artifact --plan-note --selftest
  $proof = $LASTEXITCODE
} finally {
  if (-not $engine.HasExited) { Stop-Process -Id $engine.Id -Force -ErrorAction SilentlyContinue }
  Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}
if ($proof -ne 0) {
  throw "TICKET PROOF FAILED for build $env:CONTINUUM_VERSION: the lines above name the case, and the sentence the app printed is in them."
}
"TICKET PROOF PASSED: the write was refused with no ticket in Arabic and a ticket number, ran once with it, and the same ticket again wrote nothing" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
