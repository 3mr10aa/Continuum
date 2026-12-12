<#
  Continuum update check and apply.

  Order of work, and why it is this order:
    1. GET the release feed (latest.json) from this project's own releases.
    2. GET the feed's signature (latest.json.sig) and verify it against the public key
       written below. The signature covers the feed's exact bytes, so the version, the
       download address and the SHA-256 that follow are the publisher's, not a stranger's.
       A feed that does not verify is refused, and nothing is downloaded from it.
    3. Compare that version with the installed one in version.txt.
    4. When it is newer: download the installer, check its size and SHA-256 against the
       signed feed, then run it silently and wait for it to finish.

  Exit codes: 0 = nothing to do, 10 = an update was found (and applied with -Apply),
              2 = an error, with the reason printed and logged.

  -Check       look and report; download nothing.
  -Apply       look, and if there is a newer version, install it.
  -VerifyOnly  verify one manifest against one signature file and stop. The build uses
               this to prove the signing key and this verifier agree.
  -Force       ignore the six-hour throttle between checks.
  -Quiet       progress goes to the log only.
#>
[CmdletBinding()]
param(
  [string]$AppDir = '',
  [switch]$Check,
  [switch]$Apply,
  [switch]$VerifyOnly,
  [string]$Manifest = '',
  [string]$Signature = '',
  [string]$ManifestFile = '',
  [switch]$Force,
  [switch]$Quiet,
  [string]$Feed = 'https://github.com/3mr10aa/Continuum/releases/latest/download/latest.json',
  [int]$Timeout = 900
)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

# The public half of the update signing key. The private half is a repository secret and
# exists only inside the build that signs latest.json. RSA-2048, PKCS#1 v1.5, SHA-256.
$UpdatePublicModulus = 'B417793BE0D16331BF0E992DEA452A33D12505532A786EE8DD94466A757B7BA3990465BE8743FB63482FA7C326D6787AED6825F33DC615C0CE4B93CDB2A52934E2A6079D83763FF8291CCC790C1579BD7ED482F2555444D5A1517D6B115A78B1215E7E4BA11D7501EEF0771BE8A85A7296D2FD4A18D169E88B90B3BBEBDC37AAEB3B96E26E8BFEE2D785FD595BB409E66F86D902CEE212F36AE7AC5339BDD0F5346C46398AD9C12A59160262130DB97271771669BD697DB2940F77952E606790E77499ACF408E55F114A49DABB7FFBCA421B27FD46438BD4C48A1804CB39214E4709786874A60252F44F1EF4EEF4D8B91AAED0BC0917BDE87C92D76A8CB7C21D'
$UpdatePublicExponent = '010001'

$Script:LogFile = $null
$Script:Quiet = [bool]$Quiet

function Write-Note([string]$text) {
  if (-not $Script:Quiet) { Write-Host $text }
  if ($Script:LogFile) {
    try { Add-Content -Path $Script:LogFile -Value ("{0}  {1}" -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $text) -Encoding utf8 } catch { }
  }
}

function Set-LogFile([string]$dir) {
  if (-not $dir) { return }
  $logDir = Join-Path $dir 'data'
  try {
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
    $Script:LogFile = Join-Path $logDir 'update.log'
  } catch {
    $Script:LogFile = Join-Path $env:TEMP 'continuum-update.log'
  }
}

function Convert-HexToBytes([string]$hex) {
  $h = ($hex -replace '[^0-9a-fA-F]', '')
  if ($h.Length -eq 0 -or ($h.Length % 2) -ne 0) { throw "not a hex string of whole bytes" }
  $bytes = New-Object byte[] ($h.Length / 2)
  for ($i = 0; $i -lt $bytes.Length; $i++) {
    $bytes[$i] = [Convert]::ToByte($h.Substring($i * 2, 2), 16)
  }
  return $bytes
}

# True only when $Data's exact bytes were signed by the holder of the private key.
# VerifyHash with the SHA-256 OID is the oldest RSA verify path in .NET, which is why it
# is the one used: it behaves the same on Windows PowerShell 5.1 as on PowerShell 7.
function Test-FeedSignature {
  param([byte[]]$Data, [byte[]]$Signature)
  $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider
  $rsa.PersistKeyInCsp = $false
  try {
    $p = New-Object System.Security.Cryptography.RSAParameters
    $p.Modulus = Convert-HexToBytes $UpdatePublicModulus
    $p.Exponent = Convert-HexToBytes $UpdatePublicExponent
    $rsa.ImportParameters($p)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $hash = $sha.ComputeHash($Data) } finally { $sha.Dispose() }
    $oid = [System.Security.Cryptography.CryptoConfig]::MapNameToOID('SHA256')
    return $rsa.VerifyHash($hash, $oid, $Signature)
  } finally {
    $rsa.Dispose()
  }
}

# One URL, as bytes. WebClient and not HttpClient: Windows PowerShell 5.1 does not load
# System.Net.Http by itself, so an HttpClient there fails with "cannot find type" on the
# first machine that is not a build server - which is exactly the machine this runs on.
function Get-RemoteBytes([string]$url, [int]$seconds) {
  $wc = New-Object System.Net.WebClient
  $wc.Headers['User-Agent'] = 'continuum-update'
  try {
    $task = $wc.DownloadDataTaskAsync($url)
    if (-not $task.Wait($seconds * 1000)) { throw "no answer from $url within $seconds seconds" }
    return $task.Result
  } catch {
    $inner = $_.Exception
    while ($inner -and $inner.InnerException) { $inner = $inner.InnerException }
    throw "could not fetch ${url}: $($inner.Message)"
  } finally {
    $wc.Dispose()
  }
}

# One file, then a refusal unless the SHA-256 and the size match what the signed feed said.
# Written as .part and renamed only after both checks pass, so a cut-off download can never
# be left behind looking like an installer.
function Save-RemoteFile([string]$url, [string]$dest, [string]$sha256, [long]$bytes) {
  $part = "${dest}.part"
  if (Test-Path $part) { Remove-Item $part -Force -ErrorAction SilentlyContinue }
  $wc = New-Object System.Net.WebClient
  $wc.Headers['User-Agent'] = 'continuum-update'
  try {
    Write-Note ("update: fetching {0} ({1} MB)" -f $url, [math]::Round($bytes / 1MB, 1))
    $task = $wc.DownloadFileTaskAsync($url, $part)
    if (-not $task.Wait(900000)) { throw "the download did not finish in 15 minutes" }
  } catch {
    $inner = $_.Exception
    while ($inner -and $inner.InnerException) { $inner = $inner.InnerException }
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw "could not download ${url}: $($inner.Message)"
  } finally {
    $wc.Dispose()
  }
  $got = (Get-FileHash -Path $part -Algorithm SHA256).Hash.ToLower()
  $len = (Get-Item $part).Length
  if ($bytes -gt 0 -and $len -ne $bytes) {
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw ("size mismatch: the feed says {0} bytes, the download is {1}" -f $bytes, $len)
  }
  if ($got -ne $sha256) {
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw ("sha256 mismatch: the feed says {0}, the download is {1}" -f $sha256, $got)
  }
  Move-Item -Force $part $dest
  return $dest
}

function Get-Version([string]$text) {
  $m = [regex]::Match($text, '\d+\.\d+(\.\d+)?')
  if (-not $m.Success) { throw "no version number in '$text'" }
  return [version]$m.Value
}

function Get-InstalledVersion([string]$dir) {
  $f = Join-Path $dir 'version.txt'
  if (-not (Test-Path $f)) { return [version]'0.0.0' }
  return Get-Version ((Get-Content $f -Raw).Trim())
}

function Read-Feed([byte[]]$bytes) {
  $text = [System.Text.Encoding]::UTF8.GetString($bytes)
  try { return ($text | ConvertFrom-Json) } catch { throw "the feed is not JSON: $($_.Exception.Message)" }
}

# ---- verify-only: the build's proof that the key and this verifier agree ---------------
if ($VerifyOnly) {
  if (-not $Manifest -or -not $Signature) { throw '-VerifyOnly needs -Manifest and -Signature' }
  $data = [System.IO.File]::ReadAllBytes((Resolve-Path $Manifest).Path)
  $sigText = (Get-Content $Signature -Raw).Trim()
  $sig = [Convert]::FromBase64String($sigText)
  if (Test-FeedSignature -Data $data -Signature $sig) {
    Write-Host 'verify: signature valid'
    exit 0
  }
  Write-Host 'verify: signature INVALID'
  exit 2
}

if (-not $AppDir) { $AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not (Test-Path $AppDir)) { throw "the app folder does not exist: $AppDir" }
Set-LogFile $AppDir

$installed = Get-InstalledVersion $AppDir
Write-Note "update: installed $installed"

# Six hours between checks. A launch is not an excuse to ask GitHub a question, and an
# update found now will still be there in an hour.
$stateFile = Join-Path (Join-Path $AppDir 'data') 'update-state.json'
if (-not $Force) {
  if (Test-Path $stateFile) {
    try {
      $state = Get-Content $stateFile -Raw | ConvertFrom-Json
      $last = [long]$state.last_check
      $age = [int]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - $last)
      if ($age -ge 0 -and $age -lt 21600) {
        Write-Note ("update: checked {0} minutes ago, not asking again (use -Force)" -f [int]($age / 60))
        Write-Note 'update: result up-to-date'
        exit 0
      }
    } catch { }
  }
}

try {
  if ($ManifestFile) {
    # A local manifest and its .sig, for the build's own tests of the failure paths. The
    # signature is still required, so this is not a way in: it only moves where the bytes
    # are read from.
    Write-Note "update: manifest $ManifestFile (local)"
    $feedBytes = [System.IO.File]::ReadAllBytes((Resolve-Path $ManifestFile).Path)
    $sigBytes = [System.IO.File]::ReadAllBytes((Resolve-Path "${ManifestFile}.sig").Path)
  } else {
    Write-Note "update: feed $Feed"
    $feedBytes = Get-RemoteBytes $Feed 20
    $sigUrl = "${Feed}.sig"
    $sigBytes = Get-RemoteBytes $sigUrl 20
  }
  $sigText = ([System.Text.Encoding]::ASCII.GetString($sigBytes)).Trim()
  $sig = [Convert]::FromBase64String($sigText)
  if (-not (Test-FeedSignature -Data $feedBytes -Signature $sig)) {
    throw 'the feed failed its signature check - it is not from this project, and nothing was downloaded from it'
  }
  Write-Note 'update: signature verified (RSA-2048/SHA-256)'

  $doc = Read-Feed $feedBytes
  $latestText = [string]$doc.version
  $latest = Get-Version $latestText
  Write-Note "update: latest $latest"

  $plat = $doc.platforms.'windows-x86_64'
  if (-not $plat) { throw 'the feed carries no windows-x86_64 entry' }
  $url = [string]$plat.url
  $sha = ([string]$plat.sha256).ToLower()
  $size = [long]$plat.size
  $allowed = 'https://github.com/3mr10aa/Continuum/releases/download/'
  if (-not $url.StartsWith($allowed)) { throw "the feed points at $url, which is not this project's releases" }
  if ($sha -notmatch '^[0-9a-f]{64}$') { throw "the feed's sha256 is not a sha256: $sha" }

  # A check happened and was answered; remember it whatever the answer was.
  try {
    $dir = Join-Path $AppDir 'data'
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    @{ last_check = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); latest = $latestText } | ConvertTo-Json |
      Set-Content -Path $stateFile -Encoding utf8
  } catch { }

  if ($latest -le $installed) {
    Write-Note 'update: result up-to-date'
    exit 0
  }

  Write-Note "update: result update-available $latest"
  if (-not $Apply) { exit 10 }

  $updatesDir = Join-Path $AppDir 'updates'
  if (-not (Test-Path $updatesDir)) { New-Item -ItemType Directory -Force -Path $updatesDir | Out-Null }
  $setup = Join-Path $updatesDir ("Continuum-Setup-{0}.exe" -f $latestText)
  Write-Note "update: downloading $url"
  Save-RemoteFile $url $setup $sha $size | Out-Null
  Write-Note ("update: downloaded {0} ({1} bytes, sha256 ok)" -f $setup, (Get-Item $setup).Length)

  $setupLog = Join-Path $updatesDir ("setup-{0}.log" -f $latestText)
  Write-Note "update: applying $setup"
  $p = Start-Process -FilePath $setup -PassThru -ArgumentList @(
    '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CLOSEAPPLICATIONS', "/LOG=$setupLog"
  )
  if (-not $p.WaitForExit($Timeout * 1000)) {
    throw "the installer did not finish within $Timeout seconds; see $setupLog"
  }
  if ($p.ExitCode -ne 0) { throw "the installer exited with $($p.ExitCode); see $setupLog" }

  $now = Get-InstalledVersion $AppDir
  if ($now -ne $latest) {
    throw "the installer finished but version.txt says $now, not $latest; see $setupLog"
  }
  Remove-Item $setup -Force -ErrorAction SilentlyContinue
  Write-Note "update: applied $now"
  exit 10
}
catch {
  Write-Note "update: error $($_.Exception.Message)"
  exit 2
}
