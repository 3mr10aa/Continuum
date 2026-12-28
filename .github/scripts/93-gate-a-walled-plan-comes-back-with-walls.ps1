$ErrorActionPreference = 'Stop'
$app = (Resolve-Path 'package').Path
$py  = Join-Path $app 'py\python.exe'
$plan = 'ci/drawings/synthetic-plan-187.dxf'
if (-not (Test-Path $plan)) { throw "the walled plan $plan is not in this repository, so the wall check has no file to read" }
& $py .github/scripts/walls_gate.py --dxf $plan --payload (Join-Path $app 'py') --min-walls 1
if ($LASTEXITCODE -ne 0) {
  throw ("WALLS GATE FAILED for build " + $env:CONTINUUM_VERSION + ": " + $plan + " is a walled plan (187 walls, 109 openings, no rooms, made by ci/drawings/make_synthetic_plan.py) and the reader did not return walls for it. example_2000.dwg is the table case and cannot answer this question.")
}
"walls: the walled plan came back with walls on the same call the page makes - the counts are in the line above" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
