$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$u = Join-Path $dir 'update.ps1'
python -m pip install --disable-pip-version-check --quiet cryptography
New-Item -ItemType Directory -Force -Path build | Out-Null
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build/key.pem'), ($env:CONTINUUM_UPDATE_SIGNING_KEY.TrimEnd() + "`n"), [System.Text.UTF8Encoding]::new($false))

# A small real asset that will never change (a release asset is immutable), so the
# two download cases run in a second instead of pulling 21 MB to fail.
$small = 'https://github.com/3mr10aa/Continuum/releases/download/v0.2.0/latest.json'
function Write-SignedManifest([string]$path, [string]$sha, [long]$size) {
  $doc = @{
    version  = '9.9.9'
    pub_date = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    platforms = @{ 'windows-x86_64' = @{ url = $small; sha256 = $sha; size = $size } }
  } | ConvertTo-Json -Depth 6
  [System.IO.File]::WriteAllText((Join-Path (Get-Location) $path), $doc, [System.Text.UTF8Encoding]::new($false))
  python installer/sign-manifest.py --key build/key.pem --manifest $path --out "$path.sig"
  if ($LASTEXITCODE -ne 0) { throw "signing $path failed" }
}
Write-SignedManifest 'build/bad-sha.json' ('0' * 64) 495
Write-SignedManifest 'build/bad-size.json' ('a' * 64) 12

# A manifest that was changed after it was signed: one number moves, the signature
# stays the one that was made over the original bytes.
Write-SignedManifest 'build/good.json' ('0' * 64) 495
$good = [System.IO.File]::ReadAllText((Join-Path (Get-Location) 'build/good.json'))
if (-not $good.Contains('9.9.9')) { throw "the test manifest does not carry the version this test changes" }
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'build/tampered.json'), $good.Replace('9.9.9', '9.9.8'), [System.Text.UTF8Encoding]::new($false))
Copy-Item 'build/good.json.sig' 'build/tampered.json.sig' -Force

$cases = @(
  # -Force on every case: without it the six-hour throttle answers from the last
  # check and the network is never touched, which is not the path under test.
  @{ name = 'no feed (404)';  argv = @('-Feed', 'https://github.com/3mr10aa/Continuum/releases/latest/download/does-not-exist.json', '-Force'); expect = '404' },
  @{ name = 'no network';     argv = @('-Feed', 'https://continuum-update.invalid/latest.json', '-Force'); expect = 'could not fetch' },
  @{ name = 'wrong bytes';    argv = @('-ManifestFile', 'build/bad-sha.json', '-Apply', '-Force'); expect = 'sha256 mismatch' },
  @{ name = 'cut download';   argv = @('-ManifestFile', 'build/bad-size.json', '-Apply', '-Force'); expect = 'size mismatch' },
  @{ name = 'bad signature';  argv = @('-ManifestFile', 'build/tampered.json', '-Force'); expect = 'signature check' }
)
$bad = @()
foreach ($c in $cases) {
  # No embedded quotes: pwsh quotes native arguments itself, and a literal quote
  # character here reaches powershell.exe as part of the path, which then cannot
  # find the script and exits 0xFFFD0000 (-196608).
  $argv = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $u, '-AppDir', $dir) + $c.argv
  $out = & powershell @argv 2>&1
  $code = $LASTEXITCODE
  $text = ($out | Out-String)
  $ok = ($code -eq 2) -and ($text -match [regex]::Escape($c.expect))
  Write-Host ("[{0}] {1} -> exit {2}" -f $(if ($ok) { 'ok' } else { 'FAIL' }), $c.name, $code)
  $text.Split("`n") | Where-Object { $_ -match 'update: error' } | ForEach-Object { Write-Host ("       " + $_.Trim()) }
  if (-not $ok) { $bad += $c.name }
}
if ($bad.Count -gt 0) { throw "these failure paths did not say what failed: $($bad -join ', ')" }
"failure paths: 404, no network, wrong bytes, cut download and a bad signature each say what failed, with exit 2" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
exit 0
