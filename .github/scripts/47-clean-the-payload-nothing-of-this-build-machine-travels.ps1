$ErrorActionPreference = 'Stop'
# Everything the build wrote into data\ goes, except the one file that is part of
# the product: the registry line that names the shipped model. Deleting it would
# ship a 574 MB file nothing points at.
Get-ChildItem 'package/data' -Force -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -ne 'voice_models.json' } |
  Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
if (-not (Test-Path 'package/data/voice_models.json')) { throw 'the cleaning step removed package/data/voice_models.json, which the installer ships' }
Remove-Item 'package/data/secrets' -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem 'package' -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
foreach ($forbidden in @('package/data/session.json','package/data/secrets','package/data/update-state.json')) {
  if (Test-Path $forbidden) { throw "$forbidden is still in the payload - it must never ship" }
}
$pyc = (Get-ChildItem 'package' -Recurse -File -Filter '*.pyc' | Measure-Object).Count
if ($pyc -gt 0) { throw "$pyc .pyc files are still in the payload" }
# CHECK 7 runs its harness from inside the payload because it needs the packaged
# interpreter and the packaged modules. The harness is not part of the product, and
# the payload is exactly what ships, so it leaves here. On 2026-12-15 it was the one
# real omission the install check found: 2904 payload files, 2908 installed, and
# engine\scripts\voice_smoke.py was never installed because no [Files] line names it.
Remove-Item 'package/engine' -Recurse -Force -ErrorAction SilentlyContinue
if (Test-Path 'package/engine') { throw 'the payload still carries engine\scripts\voice_smoke.py, a build harness that must not ship' }
# The converter's five names are the manifest's, not a copy of them: this list and the step that
# copies the files both named them, so a file added to the manifest was copied and never checked
# here. The rest are the payload's own and have no other list to come from.
$conv = (Get-Content ci/drawings/manifest.json -Raw | ConvertFrom-Json).converter
$needed = @($conv.files | ForEach-Object { "dwg/$($_.name)" }) + @('dwg/COPYING','dwg/SOURCE-OFFER.txt','dwg/PROVENANCE.txt') + @('shell/continuum-ui.exe','shell/msvcp140.dll','shell/vcruntime140.dll','shell/vcruntime140_1.dll','py/python.exe','py/pythonw.exe','Continuum.vbs','Continuum.bat','launcher.ps1','update.ps1','version.txt','py/Lib/site-packages/win32/win32api.pyd','py/pywintypes312.dll')
foreach ($rel in $needed) {
  if (-not (Test-Path (Join-Path 'package' $rel))) { throw "the payload is missing $rel" }
}
Write-Host "payload cleaned: no session, no secrets, no bytecode, and every file the shortcuts need is there"

# Every binary in the payload is named in NOTICE and in CREDITS.md. It is asked here, after the
# staging steps and not in the licence gate that runs before anything is built, because this is
# the first moment the binaries exist: a DLL that ships without a notice is a licence obligation
# nobody wrote down, and the licence gate cannot see a folder that has not been assembled yet.
& python tools/check-licences.py --binaries package
if ($LASTEXITCODE -ne 0) { throw "a binary in the payload is not named in NOTICE and CREDITS.md - the list is above" }
