$ErrorActionPreference = 'Stop'
$py = (Resolve-Path 'package/py/python.exe').Path
$probe = '.github/scripts/vulkan_backend_probe.py'
# The failing case first: a tree with no vulkan folder must be rejected. A checker
# that can only pass has said nothing about the payload it just approved.
$self = & $py $probe --selftest 2>&1
$selfCode = $LASTEXITCODE
$selfText = ($self | Out-String)
Write-Host $selfText
if ($selfCode -ne 0) { throw "the Vulkan check cannot fail: its own selftest rejected a good tree or accepted a bad one (exit $selfCode)" }
$said = & $py $probe 2>&1
$code = $LASTEXITCODE
$text = ($said | Out-String)
Write-Host $text
if ($code -ne 0) { throw "the payload's engine does not resolve the Vulkan build (exit $code); the lines are above" }
$text -split "`n" | Where-Object { $_ -match '^(default order|vulkan order|vulkan binary|cpu binary|ok)' } | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
"check: the payload carries the Vulkan llama.cpp build, the engine's order is vulkan then cpu when asked, and cpu when nothing is set" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
