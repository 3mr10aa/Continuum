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
  -Download    look, and if there is a newer version, download and verify it, then stop.
               It closes nothing and runs no setup: the install is a decision, and this is
               the half that may happen without one.
  -Apply       look, and if there is a newer version, install it. This is the only path
               that closes the app, and it runs only when a person asked for it.
  -VerifyOnly  verify one manifest against one signature file and stop. The build uses
               this to prove the signing key and this verifier agree.
  -Force       ignore the six-hour throttle between checks.
  -Quiet       progress goes to the log only.
#>
[CmdletBinding()]
param(
  [string]$AppDir = '',
  [switch]$Check,
  [switch]$Download,
  [switch]$Apply,
  [switch]$VerifyOnly,
  # Check the folder the app is in against the manifest it shipped with, and say so with the exit
  # code: 0 every file is there and matches, 3 something does not (and the answer names it),
  # 4 there is no manifest to check against. This is the check the apply path runs after a setup;
  # reachable on its own so a test can prove it can say no. A check that has only ever been seen
  # saying yes is not a check.
  [switch]$CheckFolder,
  [string]$Manifest = '',
  [string]$Signature = '',
  [string]$ManifestFile = '',
  [switch]$Force,
  [switch]$Quiet,
  # Empty by default, and resolved from the release list below. GitHub's /releases/latest/
  # excludes prereleases by definition, and every build this project cuts is a prerelease, so
  # a default pointing there made the check report "up to date" while a newer build existed -
  # it never saw the release it should have compared against. -Feed still overrides, which is
  # what the proof steps and any by-hand run use.
  [string]$Feed = '',
  [int]$Timeout = 900,
  # A repair that does not go through the setup at all. On a machine where Inno cannot read its
  # own data the setup cannot finish however many times it is run; the folder that ships as a
  # zip is the same install, and this is how to apply it on purpose. The fallback in the apply
  # path below uses the same code without being asked.
  [switch]$PortableOnly
)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

# The setup replaces this folder's scripts, and it cannot delete a script that is still open.
# So an update that is going to apply re-runs itself from a copy in the temp folder and lets
# the copy do the work: by the time the setup writes to the folder, nothing there is open.
# Arabic, written as UTF-8 bytes whatever the console code page is. Windows PowerShell 5.1
# writes its host output in the console's OEM code page, so an Arabic sentence sent through
# Write-Host reaches a pipe as question marks. The window reads these bytes as UTF-8.
function Write-Utf8([string]$text) {
  try {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($text + "`r`n")
    $stream = [Console]::OpenStandardOutput()
    $stream.Write($bytes, 0, $bytes.Length)
    $stream.Flush()
  } catch {
    Write-Host $text
  }
}

if ($Apply -and -not $env:CONTINUUM_UPDATER_COPY) {
  $tmpSelf = Join-Path $env:TEMP ("continuum-update-{0}.ps1" -f ([guid]::NewGuid().ToString('N')))
  $argv = @()
  foreach ($name in $PSBoundParameters.Keys) {
    $value = $PSBoundParameters[$name]
    if ($value -is [System.Management.Automation.SwitchParameter]) {
      if ($value.IsPresent) { $argv += "-$name" }
    } else {
      $argv += "-$name"
      $argv += [string]$value
    }
  }
  $innerCode = 2
  $reported = $null
  $resultFile = Join-Path $env:TEMP ("continuum-update-{0}.result" -f ([guid]::NewGuid().ToString('N')))
  # A record of this run that survives the process, in the app's own data folder. The number this
  # run hands back has been lost on a machine that applied everything, and a line that is only
  # printed is lost with it: if the file stops at "started", this run never reached its own end,
  # and if it stops after "the run returned", the loss is further down.
  $handback = Join-Path (Join-Path $AppDir 'data') 'update-handback.txt'
  $note = { param($t) try { Add-Content -LiteralPath $handback -Value ("{0}  {1}" -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $t) -Encoding utf8 } catch { } }
  try { New-Item -ItemType Directory -Force -Path (Split-Path -Parent $handback) | Out-Null } catch { }
  & $note ("started: pid {0} for {1}" -f $PID, $tmpSelf)
  try {
    Copy-Item $PSCommandPath $tmpSelf -Force
    $env:CONTINUUM_UPDATER_COPY = '1'
    $env:CONTINUUM_UPDATER_RESULT = $resultFile
    $inner = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
    & $inner -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $tmpSelf @argv
    $innerCode = $LASTEXITCODE
    # The child says what it did in a file as well as in its exit code: the code has been seen
    # arriving as -1 for a run that applied the update, and a file survives that where a
    # hand-back does not. This code is not what the person is told: the app decides from
    # update-state.json, which the child writes with ready cleared and applied set, so a lost
    # code is a wrong number in a log rather than a wrong sentence on screen. The proof reads it
    # because it is the updater's own answer about its own run, and an answer that is sometimes
    # -1 is not an answer.
    # Both numbers are said out loud, every time: which of the two was lost is the whole
    # question, and a run that says neither leaves the next reader guessing.
    & $note ("the run returned {0}" -f $innerCode)
    if (Test-Path -LiteralPath $resultFile) {
      try {
        $reported = [int]((Get-Content -LiteralPath $resultFile -Raw).Trim())
        Write-Host "update: the run returned $innerCode and its result file says $reported"
        & $note ("the result file says {0}" -f $reported)
        $innerCode = $reported
      } catch {
        Write-Host "update: the run returned $innerCode and its result file could not be read: $($_.Exception.Message)"
        & $note ("the result file could not be read: {0}" -f $_.Exception.Message)
      }
    } else {
      Write-Host "update: the run returned $innerCode and wrote no result file, so that number is the one the app gets"
      & $note 'the result file was not written'
    }
  } catch {
    Write-Host "update: error $($_.Exception.Message)"
    Write-Utf8 'التحديث ما اتمش، والنسخة اللي عندك شغالة زي ما هي.'
  } finally {
    Remove-Item Env:CONTINUUM_UPDATER_COPY -ErrorAction SilentlyContinue
    Remove-Item Env:CONTINUUM_UPDATER_RESULT -ErrorAction SilentlyContinue
    Remove-Item $tmpSelf -Force -ErrorAction SilentlyContinue
    Remove-Item $resultFile -Force -ErrorAction SilentlyContinue
  }
  & $note ("exiting {0}" -f $innerCode)
  exit $innerCode
}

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

# Every process whose executable sits inside the app folder, and nothing else. A python.exe
# installed anywhere else on this machine belongs to the person, not to this app, and is
# never returned here: the update must not end someone else's work.
function Get-RunningApp([string]$dir) {
  $root = $dir.TrimEnd('\') + '\'
  # {app}\updates holds the downloaded installers, and a setup running from there is the one
  # that will do the work - not a copy of the app to close.
  $updates = Join-Path $dir 'updates'
  $updaterScript = Join-Path $dir 'update.ps1'
  # Selection is by WMI and not by the process's own Path. This runs from a 32-bit host on a
  # 64-bit machine, and Process.Path throws for a process of the other bitness - the catch below
  # turned that into "nothing of the app is running" while the whole app was running, which is
  # how an install could land on top of a live app. Win32_Process answers for both bitnesses.
  $ids = @()
  foreach ($proc in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
    if ($null -eq $proc) { continue }
    if ($proc.ProcessId -eq $PID) { continue }
    $exe = [string]$proc.ExecutablePath
    $cmd = [string]$proc.CommandLine
    # A running copy of this script is the update, not the app. Ending it would make the app
    # report a failure for an update that applied, and the copy that is waiting for the setup
    # has "{app}\update.ps1" on its command line whether it sits in {app} or in TEMP.
    if ($cmd -and $cmd.IndexOf($updaterScript, [StringComparison]::OrdinalIgnoreCase) -ge 0) { continue }
    # A setup running out of {app}\updates, or one that names it, is the work and not the app.
    if ($exe -and $exe.StartsWith($updates, 'OrdinalIgnoreCase')) { continue }
    if ($cmd -and $cmd.IndexOf($updates, [StringComparison]::OrdinalIgnoreCase) -ge 0) { continue }
    $byExe = $exe -and $exe.StartsWith($root, 'OrdinalIgnoreCase')
    $byCmd = $cmd -and $cmd.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0
    if (-not ($byExe -or $byCmd)) { continue }
    $ids += [int]$proc.ProcessId
  }
  $found = @()
  foreach ($id in $ids) {
    $live = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($live) { $found += $live }
  }
  return $found
}

# Closes the running app politely first (the same request the window's close button makes),
# waits, and only then ends what is left. Returns what it closed, so the caller knows
# whether the app has to be opened again afterwards.
function Close-RunningApp([string]$dir) {
  $running = @(Get-RunningApp $dir)
  if ($running.Count -eq 0) { return @() }
  Write-Note ("update: {0} process(es) of the old version are running: {1}" -f $running.Count, (($running | ForEach-Object { "$($_.ProcessName) ($($_.Id))" }) -join ', '))
  foreach ($proc in $running) {
    try { if ($proc.MainWindowHandle -ne 0) { $null = $proc.CloseMainWindow() } } catch { }
  }
  $deadline = (Get-Date).AddSeconds(15)
  while ((Get-Date) -lt $deadline -and @(Get-RunningApp $dir).Count -gt 0) { Start-Sleep -Milliseconds 500 }
  foreach ($proc in @(Get-RunningApp $dir)) {
    Write-Note ("update: {0} ({1}) did not close by itself, so it is being ended" -f $proc.ProcessName, $proc.Id)
    try { Stop-Process -Id $proc.Id -Force -ErrorAction Stop } catch { Write-Note "update: could not end $($proc.Id): $($_.Exception.Message)" }
  }
  $deadline = (Get-Date).AddSeconds(15)
  while ((Get-Date) -lt $deadline -and @(Get-RunningApp $dir).Count -gt 0) { Start-Sleep -Milliseconds 500 }
  $left = @(Get-RunningApp $dir)
  if ($left.Count -gt 0) {
    # Nothing is installed over a running app. This is a failure the person is told about, not a
    # setup run into a folder that is in use: the files would be half replaced and the app would
    # keep running the old ones.
    throw ("the old version is still running ({0}), so nothing is installed over it" -f (($left | ForEach-Object { "$($_.ProcessName) ($($_.Id))" }) -join ', '))
  }
  Write-Note 'update: the old version is closed, so the setup can replace its files'
  return $running
}

# The one sentence a person reads when an update does not happen. Arabic, no English, no
# file path: the log is where the detail lives, and the window is not a terminal.
function Get-PlainReason([string]$msg) {
  if ($msg -match 'still running') { return 'البرنامج القديم ما قفلش، فالمسطّب ما قدرش يستبدل ملفاته.' }
  if ($msg -match 'exit 5|cancelled') { return 'المسطّب وقف قبل ما يكتب أي ملف.' }
  if ($msg -match 'signature') { return 'توقيع التحديث مش صحيح، فما اتحمّلش أي حاجة.' }
  if ($msg -match 'sha256|size mismatch') { return 'الملف اللي اتحمّل مش مطابق للتوقيع، فاترفض.' }
  if ($msg -match 'could not fetch|404|proxy|network') { return 'ما قدرناش نوصل لسيرفر التحديث.' }
  if ($msg -match 'did not finish within') { return 'التحديث خد وقت أطول من المسموح.' }
  return 'حصل خطأ والتحديث ما كمّلش.'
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
  $stamp = (Get-Content $f -Raw).Trim()
  # version.txt is written before the payload finishes, so on its own it is a claim rather than
  # a fact: an install cut after it leaves a folder that says the new version and holds half of
  # it, and believing that stamp means answering "up to date" for ever. The installer writes
  # install-complete.txt as its very last file, and deletes it before it starts. A stamp without
  # a matching sentinel is therefore an install that did not finish, and the honest answer is
  # "older than anything the feed offers", so the update is offered again and repairs it.
  $sentinel = Join-Path $dir 'install-complete.txt'
  if (-not (Test-Path $sentinel)) {
    Write-Note "update: version.txt says $stamp but there is no install-complete.txt, so the last install did not finish"
    return [version]'0.0.0'
  }
  $done = (Get-Content $sentinel -Raw).Trim()
  if ($done -ne $stamp) {
    Write-Note "update: version.txt says $stamp and install-complete.txt says $done, so the last install did not finish"
    return [version]'0.0.0'
  }
  return Get-Version $stamp
}

# The feed to read, found from the release list rather than from /releases/latest/.
#
# The list carries every release, prereleases included; /releases/latest/ carries only stable
# ones. This project ships prereleases, so the second URL answered with nothing to compare
# against and the check called the installed build current. The newest non-draft release wins,
# by its tag as a version, and the feed is that release's own latest.json asset. Nothing about
# trust moves: the feed is still verified against the key inside the app before anything is
# downloaded, so a feed from anywhere else still fails.
function Resolve-FeedUrl {
  $api = 'https://api.github.com/repos/3mr10aa/Continuum/releases?per_page=40'
  $headers = @{ 'User-Agent' = 'Continuum-update'; 'Accept' = 'application/vnd.github+json' }
  $rels = $null
  try {
    $rels = Invoke-RestMethod -Uri $api -Headers $headers -TimeoutSec 30
  } catch {
    Write-Note ("update: could not read the release list ({0}); falling back to the latest stable feed" -f $_.Exception.Message)
    return 'https://github.com/3mr10aa/Continuum/releases/latest/download/latest.json'
  }
  # Which channel this copy is on. A stable build is offered stable releases only: a
  # prerelease exists to be proved before anyone is offered it, and the moment a stable copy
  # could see a prerelease feed that promise is worth nothing. A build whose own version
  # carries a prerelease marker is on the other channel and sees them.
  $running = ''
  try {
    $vt = Join-Path $AppDir 'version.txt'
    if (Test-Path $vt) { $running = (Get-Content $vt -Raw).Trim() }
  } catch { $running = '' }
  $allowPrerelease = ($running -match '-')
  $best = $null
  $bestVersion = $null
  $newest = $null
  $newestVersion = $null
  foreach ($rel in @($rels)) {
    if ($rel.draft) { continue }
    if ($rel.prerelease -and -not $allowPrerelease) { continue }
    if ($rel.tag_name -notmatch '^v(\d+)\.(\d+)\.(\d+)$') { continue }
    $v = [version]$rel.tag_name.Substring(1)
    if ($null -eq $newestVersion -or $v -gt $newestVersion) { $newestVersion = $v; $newest = $rel }
    # A release is only usable if it carries the signed feed: the exe alone cannot be found or
    # verified by an updater that starts from the feed.
    if (-not (@($rel.assets) | Where-Object { $_.name -eq 'latest.json' })) { continue }
    if ($null -eq $bestVersion -or $v -gt $bestVersion) { $bestVersion = $v; $best = $rel }
  }
  if (-not $best) {
    Write-Note 'update: no release carries a signed feed; falling back to the latest stable feed'
    return 'https://github.com/3mr10aa/Continuum/releases/latest/download/latest.json'
  }
  if ($newest -and $newestVersion -gt $bestVersion) {
    # Said out loud rather than swallowed: a newer build exists and cannot be installed from
    # here because its release carries no feed. Reporting "up to date" in that case is the one
    # thing this check must never do.
    Write-Note ("update: a newer release exists, {0}, but it carries no latest.json, so it cannot be installed automatically" -f $newest.tag_name)
  }
  $asset = @($best.assets) | Where-Object { $_.name -eq 'latest.json' } | Select-Object -First 1
  Write-Note ("update: newest release with a feed is {0}{1}" -f $best.tag_name, $(if ($best.prerelease) { ' (prerelease)' } else { '' }))
  return $asset.browser_download_url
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

# One updater at a time. Two instances would share updates\Continuum-Setup-<v>.exe.part (a fixed
# name, so the second download fails) and data\update-state.json (written in place, so a reader
# can catch it half-written). The lock is an exclusive handle on a file: no privileges needed, and
# a second instance leaves quietly instead of fighting.
$lockPath = Join-Path (Join-Path $AppDir 'data') 'update.lock'
try {
  if (-not (Test-Path (Split-Path -Parent $lockPath))) { New-Item -ItemType Directory -Force -Path (Split-Path -Parent $lockPath) | Out-Null }
  $lock = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
} catch {
  Write-Note 'update: another updater holds the lock, so this one does nothing'
  exit 0
}

$installed = Get-InstalledVersion $AppDir
Write-Note "update: installed $installed"

# Six hours between checks. A launch is not an excuse to ask GitHub a question, and an
# update found now will still be there in an hour.
$stateFile = Join-Path (Join-Path $AppDir 'data') 'update-state.json'
# A reader polls this file, so it is never written in place: the bytes go to a temp name in the
# same folder and are renamed over the real one, which on NTFS is a single operation. A reader
# therefore sees either the old file or the new one, never half of either.
function Write-State($fields) {
  try {
    $json = $fields | ConvertTo-Json
    $tmp = "$stateFile.tmp"
    [System.IO.File]::WriteAllText($tmp, $json, [System.Text.UTF8Encoding]::new($false))
    if (Test-Path $stateFile) {
      try {
        # A null backup name means "no backup", but Windows PowerShell hands .NET an empty string
        # for $null and Replace refuses it ("The path is not of a legal form"), so the fallback is
        # the path that actually runs on the machine the app ships to.
        [System.IO.File]::Replace($tmp, $stateFile, [System.String]$null)
      } catch {
        # Delete and move keeps the same promise to a reader: the file is the old one, absent, or
        # the new one, never half of either - and a missing file is "nothing waiting" by contract.
        Remove-Item $stateFile -Force -ErrorAction SilentlyContinue
        [System.IO.File]::Move($tmp, $stateFile)
      }
    } else {
      [System.IO.File]::Move($tmp, $stateFile)
    }
  } catch {
    Write-Note "update: could not write the state file: $($_.Exception.Message)"
  }
}
# A check on a timer is throttled; a person pressing a button is not. -Download, -Apply and
# -CheckFolder are only ever reached because someone asked, so they always look. -CheckFolder
# was missing from this list, so it answered "checked 0 minutes ago" and exited 0 without ever
# looking at the folder: a check that reported success about something it had not done.
if (-not $Force -and -not $Download -and -not $Apply -and -not $CheckFolder) {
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

# What a failed apply has to leave behind: the old version still installed (Inno rolls back its
# own files, but nothing here relies on that silently), the downloaded setup still on disk, the
# reason in the state file for the app to show, and the window the apply closed opened again.
# These are script-scope because the outer catch is where an unexpected failure lands.
$script:setupPath = $null
$script:latestText = $null
$script:sha = $null
$script:size = 0
$script:closedApp = @()
function Set-Failed([string]$why) {
  if (-not $script:latestText) { return }
  Write-State @{ last_check = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); latest = $script:latestText;
     ready = $script:latestText; setup = $script:setupPath; sha256 = $script:sha; size = $script:size;
     downloaded_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); complete = ($script:setupPath -ne $null);
     last_error = $why }
}
function Reopen-InstalledVersion {
  if ($script:closedApp.Count -eq 0) { return }
  $bat = Join-Path $AppDir 'Continuum.bat'
  $vbs = Join-Path $AppDir 'Continuum.vbs'
  try {
    if (Test-Path $vbs) {
      Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList @("`"$vbs`"") | Out-Null
    } elseif (Test-Path $bat) {
      Start-Process -FilePath $bat -WindowStyle Hidden | Out-Null
    }
    Write-Note 'update: the app that the failed update closed has been opened again'
  } catch {
    Write-Note "update: could not reopen the app: $($_.Exception.Message)"
  }
}

function Test-ManifestExempt([string]$rel) {
  # What the setup writes, what the app writes, and what Inno generates are not the payload, so
  # the folder is not held to them. The list is by path on purpose: a rule that exempts "any
  # file that looks like a log" would exempt a payload file someone renamed.
  if ($rel -eq 'install-complete.txt' -or $rel -eq 'install-incomplete.txt' -or $rel -eq 'payload-manifest.txt') { return $true }
  if ($rel -match '(^|\\)unins[0-9]*\.(dat|exe)$') { return $true }
  if ($rel -like '*.log') { return $true }
  # The person's own folders. Nothing in them was installed, and the app writes there every day.
  if ($rel -match '^(data|workspace)(\\|$)') { return $true }
  # Derived bytecode: Python writes it from the .py beside it and rewrites it when the source's
  # timestamp changes. See the note in Test-InstallManifest.
  if ($rel -match '(^|\\)__pycache__(\\|$)') { return $true }
  if ($rel -like '*.pyc') { return $true }
  return $false
}

function Test-InstallManifest([string]$Root) {
  $manifest = Join-Path $Root 'payload-manifest.txt'
  $out = [pscustomobject]@{ Ok = $false; Bad = 0; Missing = 0; Extra = 0; Names = @(); Why = '' }
  if (-not (Test-Path -LiteralPath $manifest)) { $out.Why = 'the folder carries no payload-manifest.txt'; return $out }
  $bad = 0
  $missing = 0
  $extra = 0
  $names = @()
  $all = @(Get-Content -LiteralPath $manifest -ErrorAction SilentlyContinue)
  # A manifest with no lines used to pass: the loop never ran, $bad stayed 0, and the folder was
  # reported as matching a payload it had not described at all. An empty manifest is not a
  # folder that matches - it is a folder nothing can be said about.
  if ($all.Count -eq 0) {
    $out.Why = 'the manifest lists 0 files, so there is nothing to check the folder against'
    return $out
  }
  # The declared count is the manifest's own first line. A manifest that carries one is held to
  # it: the number of lines it actually lists has to be that number, so a file truncated in the
  # middle is not read as a smaller payload that happens to be complete.
  $declared = -1
  $first = 0
  if ($all[0] -match '^count=([0-9]+)$') { $declared = [int]$Matches[1]; $first = 1 }
  $listed = @{}
  $seen = 0
  for ($i = $first; $i -lt $all.Count; $i++) {
    $line = $all[$i]
    if ($line.Length -eq 0) { continue }
    if ($line.Length -lt 67) {
      # A line nobody can read used to be skipped without a word. It is a line the build did not
      # write, and the number of them is part of what makes the folder checkable.
      $bad = $bad + 1
      if ($names.Count -lt 6) { $names += "line $($i + 1) is not a manifest line" }
      continue
    }
    $want = $line.Substring(0, 64).ToLower()
    $rel = $line.Substring(66)
    if ($rel -match '(^|\\)__pycache__(\\|$)' -or $rel -like '*.pyc') { continue }
    $listed[$rel] = $true
    $seen = $seen + 1
    $full = Join-Path $Root $rel
    # -LiteralPath, not -Path: a payload file really is named '[Content_Types].xml' (python-docx
    # ships one), and PowerShell reads the brackets in a plain -Path as a wildcard, finds nothing,
    # and calls a file that is there missing. That is what failed the 0.5.9 update: the setup
    # installed every file correctly and this check refused to believe one of them.
    if (-not (Test-Path -LiteralPath $full)) {
      $missing = $missing + 1
      $bad = $bad + 1
      if ($names.Count -lt 6) { $names += "$rel (missing)" }
      continue
    }
    $got = ''
    try { $got = (Get-FileHash -LiteralPath $full -Algorithm SHA256).Hash.ToLower() } catch { $got = '' }
    if ($got -ne $want) {
      $bad = $bad + 1
      if ($names.Count -lt 6) { $names += "$rel (differs)" }
    }
  }
  if ($declared -ge 0 -and $declared -ne $seen) {
    $bad = $bad + 1
    if ($names.Count -lt 6) { $names += "the manifest declares $declared files and lists $seen" }
  }
  # The other direction. The check used to ask only "is every file the manifest lists there?",
  # so a file on disk that the payload never carried was invisible to it: a stale file from an
  # older build, or one someone put there, passed as part of the install.
  $rootPath = (Resolve-Path -LiteralPath $Root).Path.TrimEnd('\')
  foreach ($f in @(Get-ChildItem -LiteralPath $Root -Recurse -File -Force -ErrorAction SilentlyContinue)) {
    $rel = $f.FullName.Substring($rootPath.Length).TrimStart('\')
    if (Test-ManifestExempt $rel) { continue }
    if (-not $listed.ContainsKey($rel)) {
      $extra = $extra + 1
      $bad = $bad + 1
      if ($names.Count -lt 6) { $names += "$rel (not in the payload)" }
    }
  }
  $out.Bad = $bad
  $out.Missing = $missing
  $out.Extra = $extra
  $out.Names = $names
  $out.Ok = ($bad -eq 0)
  return $out
}

if ($CheckFolder) {
  $verdict = Test-InstallManifest -Root $AppDir
  if ($verdict.Why) {
    # Not 0: 0 already means "looked, and every file the payload lists is there and matches".
    # A folder that could not be checked is a different answer, and a caller that cannot tell
    # them apart cannot act on either.
    Write-Host "folder: cannot be checked - $($verdict.Why)"
    exit 4
  }
  if ($verdict.Ok) {
    Write-Host 'folder: every file the payload lists is there and matches'
    exit 0
  }
  Write-Host ("folder: {0} file(s) do not match what the payload lists: {1}" -f $verdict.Bad, ($verdict.Names -join ', '))
  exit 3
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
    if (-not $Feed) { $Feed = Resolve-FeedUrl }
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
  $urlOk = $url.StartsWith($allowed)
  if (-not $urlOk -and $ManifestFile -and $url.StartsWith('file://')) {
    # A local feed, named by the operator for this build's own proof, may point at a file that
    # sits beside it. Nothing else changes: the signature above has already been checked, the
    # sha256 and size below still have to match the bytes, and no feed this project signs and
    # publishes ever carries a file:// url - so a downloaded feed cannot reach this branch.
    $manDir = [System.IO.Path]::GetDirectoryName((Resolve-Path $ManifestFile).Path)
    $urlDir = [System.IO.Path]::GetDirectoryName(([System.Uri]$url).LocalPath)
    $manKey = if ($manDir) { ($manDir -replace '/', '\').TrimStart('\').TrimEnd('\').ToLowerInvariant() } else { '' }
    $urlKey = if ($urlDir) { ($urlDir -replace '/', '\').TrimStart('\').TrimEnd('\').ToLowerInvariant() } else { '' }
    if ($manKey -and ($manKey -eq $urlKey)) { $urlOk = $true }
  }
  if (-not $urlOk) { throw "the feed points at $url, which is not this project's releases" }
  if ($sha -notmatch '^[0-9a-f]{64}$') { throw "the feed's sha256 is not a sha256: $sha" }
  # The same install as a folder, for the machine the setup cannot finish on. Optional: a feed
  # without it is a feed this updater simply has nothing to fall back to, and an older updater
  # ignores the fields. Both are checked the same way as the setup's, and a bad one is dropped
  # rather than used.
  $zipUrl = [string]$plat.zip_url
  $zipSha = ([string]$plat.zip_sha256).ToLower()
  $zipSize = [long]$plat.zip_size
  if ($zipUrl -and (-not $zipUrl.StartsWith($allowed) -or $zipSha -notmatch '^[0-9a-f]{64}$' -or $zipSize -le 0)) {
    Write-Note "update: the feed's portable entry cannot be trusted, so only the setup is used"
    $zipUrl = ''
  }

  # A check happened and was answered; remember it whatever the answer was.
  try {
    $dir = Join-Path $AppDir 'data'
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    Write-State @{ last_check = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); latest = $latestText }
  } catch { }

  if ($latest -le $installed) {
    Write-Note 'update: result up-to-date'
    exit 0
  }

  Write-Note "update: result update-available $latest"
  if (-not $Apply -and -not $Download) { exit 10 }

  $updatesDir = Join-Path $AppDir 'updates'
  if (-not (Test-Path $updatesDir)) { New-Item -ItemType Directory -Force -Path $updatesDir | Out-Null }
  $setup = Join-Path $updatesDir ("Continuum-Setup-{0}.exe" -f $latestText)
  # A file that is already here and already matches the signed feed is not fetched twice:
  # applying a downloaded update later must not cost the download again.
  $haveIt = $false
  if (Test-Path $setup) {
    $got = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
    if ($got -eq $sha -and (Get-Item $setup).Length -eq $size) {
      $haveIt = $true
      Write-Note ("update: already downloaded {0} ({1} bytes, sha256 ok)" -f $setup, (Get-Item $setup).Length)
    } else {
      Write-Note ("update: the file at {0} is not the signed one, so it is fetched again" -f $setup)
      Remove-Item $setup -Force -ErrorAction SilentlyContinue
    }
  }
  if (-not $haveIt) {
    Write-Note "update: downloading $url"
    Save-RemoteFile $url $setup $sha $size | Out-Null
    Write-Note ("update: downloaded {0} ({1} bytes, sha256 ok)" -f $setup, (Get-Item $setup).Length)
  }

  # Remember what is waiting, so the app can offer it on its own terms. The setup stays on
  # disk: a person who says "later" is not asked to download 209 MB again.
  try {
    Write-State @{ last_check = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); latest = $latestText;
       ready = $latestText; setup = $setup; sha256 = $sha; size = $size;
       downloaded_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); complete = $true;
       last_error = $null }
  } catch { }

  if ($Download -and -not $Apply) {
    Write-Note "update: result ready-to-apply $latest (downloaded, not installed)"
    exit 10
  }

  $setupLog = Join-Path $updatesDir ("setup-{0}.log" -f $latestText)

  # The fallback: the same install as a folder, unpacked over the program's files.
  #
  # Why it exists: on 20 December the setup would not finish on his machine - Windows answered
  # ERROR_FILE_CORRUPT (1392) while Inno read its own data - and asked about one file at a time
  # until the folder was half there and the shortcut pointed at a script that was not. The same
  # build, unzipped by Explorer, ran. So a folder the setup cannot install is installed by
  # copying, and the manifest decides whether it worked.
  #
  # The person's own folders are never touched: data\, workspace\, models\ and updates\ stay.
  # The program's folders are cleared first, the way [InstallDelete] does in the setup, so this
  # replaces the program instead of laying new files over old ones.
  function Install-Portable([string]$Root, [string]$url, [string]$sha256, [long]$bytes, [string]$version) {
    $upd = Join-Path $Root 'updates'
    if (-not (Test-Path $upd)) { New-Item -ItemType Directory -Force -Path $upd | Out-Null }
    $zip = Join-Path $upd ("Continuum-{0}-portable.zip" -f $version)
    $keep = $false
    if (Test-Path $zip) {
      if ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -eq $sha256) { $keep = $true }
      else { Remove-Item $zip -Force -ErrorAction SilentlyContinue }
    }
    if (-not $keep) { Save-RemoteFile $url $zip $sha256 $bytes | Out-Null }
    $stage = Join-Path $upd ("stage-{0}" -f $version)
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $stage | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $stage)
    $src = Join-Path $stage 'Continuum'
    if (-not (Test-Path $src)) { throw 'the portable folder does not hold a Continuum folder inside' }
    foreach ($name in @('shell', 'py', 'continuum_mcp', 'continuum_tokens', 'autodesk_mcp', 'voice', 'dwg', 'sculta', 'llama')) {
      $old = Join-Path $Root $name
      if (Test-Path $old) { Remove-Item $old -Recurse -Force -ErrorAction SilentlyContinue }
    }
    foreach ($item in @(Get-ChildItem -Path $src -Force)) {
      if (@('data', 'workspace', 'models', 'updates') -contains $item.Name) { continue }
      Copy-Item $item.FullName (Join-Path $Root $item.Name) -Recurse -Force
    }
    Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
    return $zip
  }

  # The app may be open while its own update arrives: whoever asked for the update is looking
  # at the window. Windows will not replace a file that is running, and asking Windows' own
  # Restart Manager to close the engine fails (it is a console program with no window), so
  # the update closes the app itself before the setup runs.
  $wasOpen = @(Close-RunningApp $AppDir)

  # /RELAUNCH=1 tells the setup the app was open: it opens it again when it is done, silently,
  # on the new version. The setup does that itself, so the window comes back even when the
  # updater that ran was an older one that knows nothing about any of this.
  $setupArgs = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CLOSEAPPLICATIONS', "/LOG=$setupLog")
  if ($wasOpen.Count -gt 0) { $setupArgs += '/RELAUNCH=1' }

  Write-Note "update: applying $setup"
  # A failed apply must not cost the person the download: the setup stays on disk, the state
  # file keeps saying it is ready, and the reason is written down for the app to show. The
  # only thing that removes the setup is a verified success.
  $script:setupPath = $setup
  $script:latestText = $latestText
  $script:sha = $sha
  $script:size = $size
  $script:closedApp = $wasOpen
  if ($PortableOnly) {
    Write-Note 'update: the portable folder was asked for by name, so the setup is not run'
    $trouble = @('the setup was skipped on purpose')
  } else {
  $p = Start-Process -FilePath $setup -PassThru -ArgumentList $setupArgs
  if (-not $p.WaitForExit($Timeout * 1000)) {
    Set-Failed "the installer did not finish within $Timeout seconds"
    Reopen-InstalledVersion
    throw "the installer did not finish within $Timeout seconds; see $setupLog"
  }
  # Two things are asked of the setup, and they are different questions: did it finish, and is
  # the folder it left the folder it packed. The second one is asked of the folder itself.
  $trouble = @()
  if ($p.ExitCode -ne 0) {
    # Inno's own log names the file or step that stopped it; a few lines of it here are worth
    # more than an exit number nobody can act on.
    foreach ($line in @(Get-Content $setupLog -Tail 12 -ErrorAction SilentlyContinue)) { Write-Note "update: setup log: $line" }
    if ($p.ExitCode -eq 21) { Write-Note 'update: the setup finished and its own check says the folder is not what it packed' }
    $trouble += "the installer exited with $($p.ExitCode)"
  } else {
    # Named, not positional: the failure this replaces was 'Cannot convert value
    # PSCustomObject to type SwitchParameter' at this very call, which is what a function whose
    # parameters did not bind the way the call assumed looks like from the outside.
    $what = Get-Command Test-InstallManifest -ErrorAction SilentlyContinue
    if ($what) { Write-Note ("update: Test-InstallManifest is a {0} taking {1}" -f $what.CommandType, (($what.Parameters.Keys | Sort-Object) -join ',')) }
    else { Write-Note 'update: Test-InstallManifest is not a command in this scope' }
    Write-Note ("update: the folder to check is a {0}: {1}" -f $AppDir.GetType().Name, $AppDir)
    # NOT $check: this script has a [switch]$Check parameter, and PowerShell variable names are
    # case-insensitive, so a script-scope $check IS that parameter. Assigning the verdict object to
    # it made PowerShell convert a PSCustomObject to SwitchParameter and throw before any of the
    # checks below could run - the apply path never worked, on any machine, since this was written.
    $manifestCheck = Test-InstallManifest -Root $AppDir
    if ($manifestCheck.Why) {
      # An install made by a build that shipped no manifest cannot be checked this way. That is
      # not a failure - it is an older folder - and the version check below still applies.
      Write-Note "update: $($manifestCheck.Why), so this folder cannot be checked against one"
    } elseif (-not $manifestCheck.Ok) {
      $detail = if ($manifestCheck.Names.Count -gt 0) { ': ' + ($manifestCheck.Names -join ', ') } else { '' }
      $trouble += "the installer left $($manifestCheck.Bad) file(s) that do not match what it packed$detail"
    }
  }
  }

  # The setup could not do it on this machine. The same build travels as a folder, and that is
  # the path that works where Inno cannot read its own data. One attempt, then the honest
  # failure - never a folder that half exists and a stamp that says it does not.
  if ($trouble.Count -gt 0 -and $zipUrl) {
    Write-Note "update: $($trouble -join '; '); trying the portable folder instead"
    try {
      Install-Portable $AppDir $zipUrl $zipSha $zipSize $latestText | Out-Null
      $manifestCheck = Test-InstallManifest -Root $AppDir
      if ($manifestCheck.Ok) {
        Write-Note 'update: the portable folder replaced the setup on this machine'
        $trouble = @()
      } else {
        $detail = if ($manifestCheck.Names.Count -gt 0) { ': ' + ($manifestCheck.Names -join ', ') } else { '' }
        $trouble += "the portable folder left $($manifestCheck.Bad) file(s) that do not match$detail"
      }
    } catch {
      $trouble += "the portable folder failed too: $($_.Exception.Message)"
    }
  }

  $now = Get-InstalledVersion $AppDir
  if ($trouble.Count -eq 0 -and $now -ne $latest) {
    $trouble += "the folder says $now, not $latest"
  }
  if ($trouble.Count -gt 0) {
    Set-Failed ($trouble -join '; ')
    Reopen-InstalledVersion
    throw (($trouble -join '; ') + "; see $setupLog")
  }
  Remove-Item $setup -Force -ErrorAction SilentlyContinue
  Write-Note "update: applied $now"
  # Nothing is waiting any more: the state says which version is installed and keeps the
  # check's timestamp, so the next launch neither offers this update again nor asks GitHub
  # the same question within the hour.
  try {
    Write-State @{ last_check = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); latest = $now;
       ready = $null; setup = $null; sha256 = $null; size = $null;
       downloaded_at = $null; complete = $null; last_error = $null;
       applied = $now; applied_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
  } catch { }

  # The setup opened the app again on the new version because it was open when the update
  # began; nothing to start here.
  if ($wasOpen.Count -gt 0) {
    Write-Note 'update: the app was open, so the setup opens it again on the new version'
  }
  # The last line before the code. A run that prints this and is then reported as -1 says the
  # work landed and the exit code did not reach the caller, which is a different fault from an
  # update that did not apply - and the two used to look identical from the outside.
  Write-Note 'update: applied and done, exiting 10'
  # The code the caller will read, written down before the process ends. The outer run hands its
  # child's exit code back to the caller, and on this machine that hand-back has been seen
  # arriving as -1 for a run that applied everything; a file cannot be lost that way.
  if ($env:CONTINUUM_UPDATER_RESULT) {
    try {
      Set-Content -LiteralPath $env:CONTINUUM_UPDATER_RESULT -Value '10' -Encoding ascii
      Write-Host "update: the result file is written, exiting 10"
    } catch {
      Write-Host "update: the result file could not be written ($($_.Exception.Message)), exiting 10 anyway"
    }
  }
  exit 10
}
catch {
  Write-Note "update: error $($_.Exception.Message)"
  # The message names the type, not the line. A run that says only 'Cannot convert value
  # PSCustomObject to SwitchParameter' costs a whole build to read, so the line is written
  # down here: the script, the number, and the statement itself.
  try {
    $at = $_.InvocationInfo
    if ($at) { Write-Note ("update: at line {0}: {1}" -f $at.ScriptLineNumber, ([string]$at.Line).Trim()) }
    Write-Note ("update: stack: " + (($_.ScriptStackTrace -split "`n")[0]))
  } catch { }
  # Anything that got this far with a setup in hand leaves the same trail: the reason in the
  # state file, the download kept, and the window opened again. A setup deleted or quarantined
  # between the hash check and the launch lands here, and used to leave ready set with no error.
  Set-Failed $_.Exception.Message
  Reopen-InstalledVersion
  # Last line, so it is the one left in front of the person: Arabic, no path, and written as
  # UTF-8 so it survives the pipe to the window.
  Write-Utf8 ("التحديث ما اتمش: {0} النسخة اللي عندك شغالة زي ما هي، والتفاصيل محفوظة في سجل التحديث جوه مجلد البرنامج." -f (Get-PlainReason $_.Exception.Message))
  exit 2
}
