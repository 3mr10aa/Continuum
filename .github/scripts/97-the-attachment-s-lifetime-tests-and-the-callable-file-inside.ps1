$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$py = Join-Path $app 'py\python.exe'
$engine = Join-Path $app 'engine'
if (-not (Test-Path $py)) { throw "no payload python at $py, so the engine's own tests cannot run" }
New-Item -ItemType Directory -Force -Path (Join-Path $engine 'tests') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $engine 'scripts') | Out-Null
Copy-Item 'engine\tests\test_chat_attachment_lifetime.py' (Join-Path $engine 'tests') -Force
Copy-Item 'engine\tests\test_callable_through_chat.py' (Join-Path $engine 'tests') -Force
Copy-Item '.github\scripts\run_chat_tests.py' (Join-Path $engine 'scripts') -Force
$env:PYTHONPATH = $engine
# The DWG branch is his case, and without a real DWG it skips rather than passing. The
# chain step already fetched example_r14.dwg for the attachments proof, so the same file
# is handed to the tests; if it is not there the step stops instead of skipping.
$dwg = Join-Path $env:RUNNER_TEMP 'attach-drawings\example_r14.dwg'
if (-not (Test-Path $dwg)) {
  $found = @(Get-ChildItem -Recurse $env:RUNNER_TEMP -Filter 'example_r14.dwg' -ErrorAction SilentlyContinue | Select-Object -First 1)
  if ($found.Count -eq 0) { throw "no example_r14.dwg under $env:RUNNER_TEMP, so the DWG branch of the attachment test cannot run - and a skip there is not a pass" }
  $dwg = $found[0].FullName
}
$env:CONTINUUM_TEST_DWG = $dwg
Write-Host "attachment lifetime: DWG for the DWG branch: $dwg"
# The DWG branch reads the file through the engine's own converter, and a test process is
# not the app: no PATH entry, no settings file, so converters.converter_path found nothing
# and the test failed with dwg_no_converter - the test environment, not the product. The
# converter the payload ships is handed to it by name.
$conv = Join-Path $app 'dwg\dwg2dxf.exe'
if (-not (Test-Path $conv)) { throw "the payload has no converter at $conv, so the DWG branch of the attachment test cannot read a DWG - and a skip there is not a pass" }
$env:DWG2DXF = $conv
Write-Host "attachment lifetime: converter for the DWG branch: $conv"
$runner = Join-Path $engine 'scripts\run_chat_tests.py'
Write-Host "attachment lifetime: running $(Join-Path $engine 'tests\test_chat_attachment_lifetime.py') on $py"
& $py $runner --file (Join-Path $engine 'tests\test_chat_attachment_lifetime.py') --label 'attachment lifetime' --no-skips 2>&1 | Tee-Object -Variable lifetime
$lifetimeCode = $LASTEXITCODE
$lifetime | Where-Object { $_ -match '^(attachment lifetime|Traceback|  File |[A-Za-z]*Error)' } |
  Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($lifetimeCode -eq 2) { throw "the attachment lifetime tests could not be imported, so nothing in that file ran - that is not a pass" }
if ($lifetimeCode -eq 3) { throw "an attachment test skipped on the built tree, and a skip there is not a pass - the DWG branch is his case; the name and reason are above" }
if ($lifetimeCode -ne 0) { throw "the attachment lifetime tests failed on the built tree; the names are above" }
Write-Host "callable through chat: recorded, not gated - the same names fail with and without the attachment change (the shell lane's stash run)"
& $py $runner --file (Join-Path $engine 'tests\test_callable_through_chat.py') --label 'callable through chat' 2>&1 | Tee-Object -Variable callable
$callableCode = $LASTEXITCODE
$callable | Where-Object { $_ -match '^(callable through chat|Traceback|  File |[A-Za-z]*Error)' } |
  Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($callableCode -eq 2) { throw "the callable file could not be imported, so its result says nothing either way" }
Write-Host "callable through chat: exit $callableCode - recorded above, not a gate on this build"

# The live line: the process it opens, the chunk it refuses, the press it sweeps, and
# the machine with no engine. A skip here is not a pass - these tests need no model
# and no network, only the module the payload carries.
Copy-Item 'engine\tests\test_voice_stream.py' (Join-Path $engine 'tests') -Force
& $py $runner --file (Join-Path $engine 'tests\test_voice_stream.py') --label 'live line' --no-skips 2>&1 | Tee-Object -Variable liveline
$liveCode = $LASTEXITCODE
$liveline | Where-Object { $_ -match '^(live line|Traceback|  File |[A-Za-z]*Error)' } |
  Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
if ($liveCode -eq 3) { throw 'a live-line test skipped on the built tree, and a skip there is not a pass' }
if ($liveCode -ne 0) { throw "the live-line tests failed on the built tree; the names are above" }
Write-Host "live line: exit $liveCode"
