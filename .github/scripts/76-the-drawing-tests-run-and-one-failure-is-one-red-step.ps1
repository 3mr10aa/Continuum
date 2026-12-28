$ErrorActionPreference = 'Stop'
python -m pip install --disable-pip-version-check --quiet -r engine/requirements-lock-win.txt
if ($LASTEXITCODE -ne 0) { throw "the engine's pinned dependencies could not be installed (exit $LASTEXITCODE), so the drawing tests cannot run" }
python -m pip install --disable-pip-version-check --quiet pytest==8.4.2
if ($LASTEXITCODE -ne 0) { throw "pytest 8.4.2 could not be installed (exit $LASTEXITCODE), so the drawing tests cannot run" }
# Two of these read a DWG through the converter this build ships, and they look for it
# on PATH: without it they report dwg_no_converter and fail, which says nothing about
# the fix (run 50822626216). The payload's copy is the same one the app uses.
$dwgDir = Join-Path (Get-Location).Path 'package\dwg'
if (-not (Test-Path -LiteralPath (Join-Path $dwgDir 'dwg2dxf.exe'))) { throw "the payload carries no dwg2dxf.exe at $dwgDir, so the tests that need a converter cannot run - this step does not skip them" }
$env:PATH = "$dwgDir;$env:PATH"
Write-Host ("converter on PATH: {0}" -f $dwgDir)
$files = @(
  'engine/tests/test_drawing_geometry_reaches_the_model.py',
  'engine/tests/test_dwg_inspect_route.py',
  'engine/tests/test_geometry_route.py',
  'engine/tests/test_block_placement.py',
  'engine/tests/test_converter_lookup.py',
  'engine/tests/test_local_runtime_libredwg.py'
)
# One process per file, and the reason goes into the log itself:
$bad = @()
Write-Host ("one pytest run per file, not one call for all six: the suite carries state between tests through data_dir, and test_drawing_geometry_reaches_the_model.py fails behind the others with FileNotFoundError .../data_dir/collector/collector-20261221.jsonl and passes alone (4 passed). That is a defect of the suite, not of the fix, and it is not fixed here: this step would rather run each file on its own than go red for a reason that has nothing to do with the change.")
foreach ($f in $files) {
  Write-Host ("---- {0}" -f $f)
  python -m pytest -q $f
  if ($LASTEXITCODE -ne 0) { $bad += ("{0} (exit {1})" -f $f, $LASTEXITCODE) }
}
if ($bad.Count -gt 0) { throw ("these files failed, each in its own run: " + ($bad -join '; ')) }
"drawing tests: $($files.Count) files, each in its own pytest run, all passed" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
