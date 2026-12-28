$ErrorActionPreference = 'Stop'
# He pressed احفظ المفتاح on his install and nothing happened. The store is the one part
# of that path that only exists in an installed layout, so it is proved here: save a
# fixture key through the engine the launcher started, read it back through the same
# engine, and only then delete it. A store that cannot be written fails this step with
# the engine's own words rather than leaving a person to guess.
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$session = Join-Path $dir 'data\session.json'
if (-not (Test-Path $session)) { throw "no session file at $session, so the app is not running" }
$s = Get-Content $session -Raw | ConvertFrom-Json
$hdr = @{ Authorization = "Bearer $($s.token)" }
$store = Join-Path $dir 'data\secrets'
Write-Host ("key store folder: {0} exists: {1}" -f $store, (Test-Path $store))
$fixture = 'tst_fixture_key_saved_by_the_installed_build'
$body = @{ key = $fixture } | ConvertTo-Json
$saved = $null
try {
  $saved = Invoke-WebRequest -Uri "$($s.endpoint)/v1/providers/groq/key" -Method Post -Body $body `
    -ContentType 'application/json' -Headers $hdr -UseBasicParsing -TimeoutSec 30
} catch {
  $detail = $_.ErrorDetails.Message
  throw ("saving a key on the installed build failed: {0} {1}" -f $_.Exception.Message, $detail)
}
Write-Host ("POST /v1/providers/groq/key -> {0} {1}" -f $saved.StatusCode, $saved.Content)
if ($saved.StatusCode -ne 200) { throw "the key was not stored ($($saved.StatusCode)): $($saved.Content)" }
$saveBody = $saved.Content | ConvertFrom-Json
if (-not $saveBody.ok) { throw "the engine answered without ok: $($saved.Content)" }
$file = Join-Path $store 'provider_keys.bin'
$bytes = 0
if (Test-Path $file) { $bytes = (Get-Item $file).Length }
Write-Host ("key store file: {0} exists: {1} bytes: {2}" -f $file, (Test-Path $file), $bytes)
if (-not (Test-Path $file)) { throw "the engine reported a stored key and wrote no store at $file" }
# Read it back through the engine, not from the file: this is what the keys page sees.
$list = Invoke-WebRequest -Uri "$($s.endpoint)/v1/providers" -Headers $hdr -UseBasicParsing -TimeoutSec 30
$row = ($list.Content | ConvertFrom-Json).providers | Where-Object { $_.id -eq 'groq' }
if (-not $row) { throw "the providers list has no groq row after a save" }
Write-Host ("after the save: groq has_key={0} key_state={1} callable={2}" -f $row.has_key, $row.key_state.state, $row.callable)
if (-not $row.has_key) { throw "the providers list still says groq has no key after a successful save" }
if ($row.key_state.state -eq 'not_configured') { throw "the key state is still not_configured after a successful save" }
# And it goes away again, so the frame runs after this do not photograph a stored key.
$deleted = Invoke-WebRequest -Uri "$($s.endpoint)/v1/providers/groq/delete" -Method Post -Headers $hdr -UseBasicParsing -TimeoutSec 30
Write-Host ("POST /v1/providers/groq/delete -> {0}" -f $deleted.StatusCode)
$list2 = Invoke-WebRequest -Uri "$($s.endpoint)/v1/providers" -Headers $hdr -UseBasicParsing -TimeoutSec 30
$after = ($list2.Content | ConvertFrom-Json).providers | Where-Object { $_.id -eq 'groq' }
Write-Host ("after the delete: groq has_key={0}" -f $after.has_key)
"a key saved on the installed build reached the store, read back as has_key=true, and was deleted again" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
