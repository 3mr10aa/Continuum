$ErrorActionPreference = 'Stop'
python -m pip install --disable-pip-version-check --quiet cryptography
$setup = Get-Item "out/Continuum-Setup-$env:CONTINUUM_VERSION.exe"
$sha = (Get-FileHash $setup.FullName -Algorithm SHA256).Hash.ToLower()
$manifest = [ordered]@{
  version  = $env:CONTINUUM_VERSION
  notes    = "Continuum $($env:CONTINUUM_VERSION) for Windows x64: per-user install, Start Menu and Desktop shortcuts, uninstaller, and updates from this repository's releases."
  pub_date = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
  platforms = [ordered]@{
    'windows-x86_64' = [ordered]@{
      url    = "https://github.com/$env:GITHUB_REPOSITORY/releases/download/v$($env:CONTINUUM_VERSION)/$($setup.Name)"
      sha256 = $sha
      size   = $setup.Length
      # The same install as a folder, for the machine the setup cannot finish on.
      # Optional by design: an older updater ignores it, and a feed without it is a
      # feed this updater falls back from silently.
      zip_url    = "https://github.com/$env:GITHUB_REPOSITORY/releases/download/v$($env:CONTINUUM_VERSION)/Continuum-$($env:CONTINUUM_VERSION)-portable.zip"
      zip_sha256 = $env:PORTABLE_SHA
      zip_size   = [long]$env:PORTABLE_SIZE
    }
  }
}
$manifest | ConvertTo-Json -Depth 6 | Set-Content -Path 'out/latest.json' -Encoding utf8NoBOM
if (-not $env:CONTINUUM_UPDATE_SIGNING_KEY) { throw "the CONTINUUM_UPDATE_SIGNING_KEY secret is not set" }
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build-signing-key.pem'), ($env:CONTINUUM_UPDATE_SIGNING_KEY.TrimEnd() + "`n"), [System.Text.UTF8Encoding]::new($false))
try {
  python installer/sign-manifest.py --key build-signing-key.pem --manifest out/latest.json --out out/latest.json.sig
  if ($LASTEXITCODE -ne 0) { throw "signing failed with $LASTEXITCODE" }
} finally {
  Remove-Item 'build-signing-key.pem' -Force -ErrorAction SilentlyContinue
}
Get-Content out/latest.json | Write-Host
powershell -NoProfile -ExecutionPolicy Bypass -File package/update.ps1 -VerifyOnly -Manifest out/latest.json -Signature out/latest.json.sig
if ($LASTEXITCODE -ne 0) { throw "the feed does not verify against the key that is inside the app" }
