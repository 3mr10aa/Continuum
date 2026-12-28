$ErrorActionPreference = 'Stop'
$text = [System.IO.File]::ReadAllText((Join-Path (Get-Location) 'build/sample.json'))
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build/tampered.json'), $text.Replace('9.9.9', '9.9.8'), [System.Text.UTF8Encoding]::new($false))
powershell -NoProfile -ExecutionPolicy Bypass -File package/update.ps1 -VerifyOnly -Manifest build/tampered.json -Signature build/sample.json.sig
$code = $LASTEXITCODE
if ($code -ne 2) { throw "the verifier accepted a tampered manifest (exit $code, expected 2)" }
Write-Host "the verifier refused the tampered manifest with exit 2, as it must"
# The last native command exited 2 on purpose; the runner would take that as
# this step's failure, so the step states its own result.
exit 0
"signature: the key signs, the shipped verifier accepts it, and a one-byte change is refused" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
