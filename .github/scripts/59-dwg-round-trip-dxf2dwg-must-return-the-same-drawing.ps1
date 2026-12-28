$ErrorActionPreference = 'Stop'
$env:CONTINUUM_PY = (Resolve-Path 'package/py/python.exe').Path
# Nothing follows this line on purpose: the script ends with `exit $code`, so the
# step's own exit code is the round trip's. A line after it would be code that never
# ran, and a step whose code never ran is not a step that passed.
./ci/dwg-roundtrip.ps1
