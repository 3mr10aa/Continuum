<#
  The local-manifest option must not widen where a feed may point.

  -ManifestFile exists for this build's own proofs: a signed feed named on the command line
  whose url points at a file that sits beside it. That is the only case it opens. A feed the
  updater DOWNLOADS keeps the releases-url rule whatever it says, and a local manifest still
  has to pass the signature, the sha256 and the size. Every case below throws if its rule
  stops holding - a case that printed its expectation instead would be a note, not a test.
#>
$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
$updater = Join-Path $root 'package/update.ps1'
$key = Join-Path $root 'build/signing-key.pem'
if (-not (Test-Path $key)) { throw "no signing key at $key, so no feed can be signed for this test" }

$work = Join-Path $root 'build/feed-dest'
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
$inside = Join-Path $work 'inside'
$outside = Join-Path $work 'outside'
New-Item -ItemType Directory -Force -Path $inside | Out-Null
New-Item -ItemType Directory -Force -Path $outside | Out-Null

# The bytes a real update would carry, small enough to copy and hashed the same way.
$payload = Join-Path $inside 'Continuum-Setup-9.9.9.exe'
$bytes = New-Object byte[] 512
for ($i = 0; $i -lt $bytes.Length; $i++) { $bytes[$i] = [byte]($i % 251) }
[System.IO.File]::WriteAllBytes($payload, $bytes)
$payloadSize = (Get-Item $payload).Length
$payloadSha = (Get-FileHash $payload -Algorithm SHA256).Hash.ToLower()
$outsidePayload = Join-Path $outside 'Continuum-Setup-9.9.9.exe'
Copy-Item $payload $outsidePayload -Force

function New-SignedFeed([string]$path, [string]$url, [string]$sha, [long]$size) {
  $doc = @{ version = '9.9.9'; platforms = @{ 'windows-x86_64' = @{ url = $url; sha256 = $sha; size = $size } } } | ConvertTo-Json -Depth 6
  [System.IO.File]::WriteAllText($path, $doc, [System.Text.UTF8Encoding]::new($false))
  python installer/sign-manifest.py --key $key --manifest $path --out "$path.sig" | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "signing $path failed with $LASTEXITCODE" }
}

function New-FakeApp([string]$name) {
  $app = Join-Path $work $name
  New-Item -ItemType Directory -Force -Path (Join-Path $app 'data') | Out-Null
  [System.IO.File]::WriteAllText((Join-Path $app 'version.txt'), "0.1.0`n", [System.Text.UTF8Encoding]::new($false))
  [System.IO.File]::WriteAllText((Join-Path $app 'install-complete.txt'), "0.1.0`n", [System.Text.UTF8Encoding]::new($false))
  return $app
}

function Invoke-Updater([string[]]$arguments) {
  $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $updater @arguments 2>&1 | Out-String
  return @{ code = $LASTEXITCODE; out = $out }
}

$notReleases = "which is not this project's releases"

function Assert-Refused([string]$label, [hashtable]$result, [string]$because) {
  if ($result.code -ne 2) { throw "$label was not refused (exit $($result.code), expected 2): $($result.out)" }
  if ($result.out -notmatch [regex]::Escape($because)) { throw "$label was refused for the wrong reason - expected '$because': $($result.out)" }
  Write-Host "refused, as it must be: $label"
}

# The feeds in cases 1 and 2 are fetched over HTTP from this machine, so what is refused is a
# feed the updater DOWNLOADED - the branch -ManifestFile must not reach.
$port = 8791
$server = Start-Process -FilePath 'python' -ArgumentList '-m', 'http.server', "$port", '--bind', '127.0.0.1' -WorkingDirectory $work -PassThru
Start-Sleep -Seconds 3
try {
  # 1. A downloaded feed pointing at a file:// url: refused.
  New-SignedFeed (Join-Path $work 'net-file.json') ([uri]$payload).AbsoluteUri $payloadSha $payloadSize
  $app = New-FakeApp 'app-net-file'
  Assert-Refused 'a downloaded feed pointing at a file:// url' `
    (Invoke-Updater @('-AppDir', $app, '-Download', '-Force', '-Feed', "http://127.0.0.1:$port/net-file.json")) $notReleases

  # 2. A downloaded feed pointing at another site: refused.
  New-SignedFeed (Join-Path $work 'net-evil.json') 'https://example.invalid/Continuum-Setup-9.9.9.exe' $payloadSha $payloadSize
  $app = New-FakeApp 'app-net-evil'
  Assert-Refused 'a downloaded feed pointing at another site' `
    (Invoke-Updater @('-AppDir', $app, '-Download', '-Force', '-Feed', "http://127.0.0.1:$port/net-evil.json")) $notReleases
} finally {
  Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
}

# 3. A local manifest whose url leaves its own folder: refused. This is the edge of what
#    -ManifestFile opens, and it has to stay an edge.
$localOut = Join-Path $inside 'local-outside.json'
New-SignedFeed $localOut ([uri]$outsidePayload).AbsoluteUri $payloadSha $payloadSize
$app = New-FakeApp 'app-local-outside'
Assert-Refused 'a local manifest pointing outside its own folder' `
  (Invoke-Updater @('-AppDir', $app, '-Download', '-Force', '-ManifestFile', $localOut)) $notReleases

# 4. The one case that is opened: a local manifest pointing at a file beside it. It must reach
#    the download and answer 10 - if this one fails, the case above proves nothing about the rest.
$localOk = Join-Path $inside 'local-ok.json'
New-SignedFeed $localOk ([uri]$payload).AbsoluteUri $payloadSha $payloadSize
$app = New-FakeApp 'app-local-ok'
$r = Invoke-Updater @('-AppDir', $app, '-Download', '-Force', '-ManifestFile', $localOk)
if ($r.code -ne 10) { throw "a local feed pointing at a file beside it was refused (exit $($r.code), expected 10): $($r.out)" }
$staged = Join-Path $app 'updates/Continuum-Setup-9.9.9.exe'
if (-not (Test-Path $staged)) { throw "the local feed answered 10 and nothing was written to ${staged}: $($r.out)" }
if ((Get-FileHash $staged -Algorithm SHA256).Hash.ToLower() -ne $payloadSha) { throw "the file the local feed produced is not the signed one" }
Write-Host "accepted, as it must be: a local feed pointing at a file beside it (exit 10, $payloadSize bytes, sha256 matches)"

# 5. The sha256 stays mandatory in that case.
$localBadSha = Join-Path $inside 'local-bad-sha.json'
New-SignedFeed $localBadSha ([uri]$payload).AbsoluteUri ('0' * 64) $payloadSize
$app = New-FakeApp 'app-local-bad-sha'
$r = Invoke-Updater @('-AppDir', $app, '-Download', '-Force', '-ManifestFile', $localBadSha)
if ($r.code -ne 2 -or $r.out -notmatch 'sha256') { throw "a local feed with the wrong sha256 was not refused on its sha256 (exit $($r.code)): $($r.out)" }
Write-Host "refused, as it must be: a local feed whose sha256 is not the file's"

# 6. The size stays mandatory in that case.
$localBadSize = Join-Path $inside 'local-bad-size.json'
New-SignedFeed $localBadSize ([uri]$payload).AbsoluteUri $payloadSha ($payloadSize + 1)
$app = New-FakeApp 'app-local-bad-size'
$r = Invoke-Updater @('-AppDir', $app, '-Download', '-Force', '-ManifestFile', $localBadSize)
if ($r.code -ne 2 -or $r.out -notmatch 'size') { throw "a local feed with the wrong size was not refused on its size (exit $($r.code)): $($r.out)" }
Write-Host "refused, as it must be: a local feed whose size is not the file's"

# 7. The signature stays mandatory in that case: the .sig is for other bytes.
$signed = Join-Path $inside 'signed.json'
New-SignedFeed $signed ([uri]$payload).AbsoluteUri $payloadSha $payloadSize
$localBadSig = Join-Path $inside 'local-bad-sig.json'
[System.IO.File]::WriteAllText($localBadSig, ([System.IO.File]::ReadAllText($signed)).Replace('9.9.9', '9.9.8'), [System.Text.UTF8Encoding]::new($false))
Copy-Item "$signed.sig" "$localBadSig.sig" -Force
$app = New-FakeApp 'app-local-bad-sig'
$r = Invoke-Updater @('-AppDir', $app, '-Download', '-Force', '-ManifestFile', $localBadSig)
if ($r.code -ne 2 -or $r.out -notmatch 'signature') { throw "a local feed whose signature is for other bytes was not refused on its signature (exit $($r.code)): $($r.out)" }
Write-Host "refused, as it must be: a local feed whose signature is for other bytes"

Write-Host "feed destinations: a downloaded feed may only point at this project's releases, a local feed only at a file beside it, and the signature, sha256 and size are required in every case"
