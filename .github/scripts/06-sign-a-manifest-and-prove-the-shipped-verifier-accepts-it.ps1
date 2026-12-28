$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path build | Out-Null
$sample = @{ version = '9.9.9'; platforms = @{ 'windows-x86_64' = @{ url = 'https://github.com/3mr10aa/Continuum/releases/download/v9.9.9/x.exe'; sha256 = ('0' * 64); size = 1 } } } | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build/sample.json'), $sample, [System.Text.UTF8Encoding]::new($false))
python installer/sign-manifest.py --key build/signing-key.pem --manifest build/sample.json --out build/sample.json.sig
powershell -NoProfile -ExecutionPolicy Bypass -File package/update.ps1 -VerifyOnly -Manifest build/sample.json -Signature build/sample.json.sig
if ($LASTEXITCODE -ne 0) { throw "the verifier rejected a correctly signed manifest (exit $LASTEXITCODE)" }
