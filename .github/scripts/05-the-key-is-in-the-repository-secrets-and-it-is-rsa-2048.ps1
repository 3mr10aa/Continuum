$ErrorActionPreference = 'Stop'
if (-not $env:CONTINUUM_UPDATE_SIGNING_KEY) {
  throw "the CONTINUUM_UPDATE_SIGNING_KEY secret is not set, so no update can be signed"
}
$pem = $env:CONTINUUM_UPDATE_SIGNING_KEY.TrimEnd() + "`n"
if ($pem -notmatch 'BEGIN (RSA )?PRIVATE KEY') { throw "the secret is not a PEM private key" }
New-Item -ItemType Directory -Force -Path build | Out-Null
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build/signing-key.pem'), $pem, [System.Text.UTF8Encoding]::new($false))
python installer/sign-manifest.py --key build/signing-key.pem --print-public
if ($LASTEXITCODE -ne 0) { throw "the signing key could not be read (exit $LASTEXITCODE)" }
