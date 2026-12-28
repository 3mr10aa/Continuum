$ErrorActionPreference = 'Stop'
$root = (Resolve-Path 'package').Path
$lines = New-Object System.Collections.Generic.List[string]
$unreadable = New-Object System.Collections.Generic.List[string]
foreach ($f in @(Get-ChildItem $root -Recurse -File -Force | Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) })) {
  $rel = $f.FullName.Substring($root.Length + 1)
  if ($rel -eq 'install-complete.txt') { continue }
  if ($rel -match '(^|\\)__pycache__(\\|$)' -or $rel -like '*.pyc') { continue }
  # Not payload: conversations\chat.jsonl and conversations\current appear the moment
  # a proof opens the chat from package\. Counting them made the setup's own check
  # fail with 21 on two files that were never meant to travel.
  if ($rel -match '^conversations(\\|$)') { continue }
  # Read through the file's own stream, and name a file that cannot be read: the first
  # cut called Get-FileHash straight and one null answer stopped the whole build with
  # "You cannot call a method on a null-valued expression" and no file named.
  $full = $f.FullName
  if ($full.Length -gt 250) { $full = '\\?\' + $full }
  try {
    $stream = [System.IO.File]::Open($full, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
      $sha = [System.Security.Cryptography.SHA256]::Create()
      try { $h = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLower() }
      finally { $sha.Dispose() }
    } finally { $stream.Dispose() }
    $lines.Add("$h  $rel")
  } catch {
    $unreadable.Add("$rel : $($_.Exception.Message)")
  }
}
if ($unreadable.Count -gt 0) {
  foreach ($u in $unreadable) { Write-Host "unreadable: $u" }
  throw "$($unreadable.Count) file(s) in the payload could not be hashed, so the setup could not check them; they are named above"
}
# The manifest declares its own file count on line 1; the setup and the folder check read
# it and refuse a manifest whose lines do not add up, so one cut off in the middle is not
# read as a smaller payload that happens to be complete. Counted from $lines after the
# filter that built it (every entry is a "<sha256>  <path>" line), never from raw lines.
$manifestLines = @("count=$($lines.Count)") + $lines
$manifestLines | Set-Content -Path 'installer/payload-manifest.txt' -Encoding utf8NoBOM
$bytes = (@(Get-ChildItem $root -Recurse -File -Force) | Measure-Object -Property Length -Sum).Sum
# Read the file back: a number printed from the variable it came from proves nothing.
$written = @(Get-Content -LiteralPath 'installer/payload-manifest.txt')
$declared = -1
if ($written.Count -gt 0 -and $written[0] -match '^count=([0-9]+)$') { $declared = [int]$Matches[1] }
$carried = @($written | Where-Object { $_ -match '^[0-9a-f]{64}  ' }).Count
Write-Host ("payload manifest: declares {0}, carries {1} file line(s), {2} line(s) in the file, {3} bytes, {4}" -f $declared, $carried, $written.Count, $bytes, (Resolve-Path 'installer/payload-manifest.txt').Path)
if ($declared -ne $carried) { throw "the payload manifest declares $declared file(s) and carries $carried file line(s); a count that disagrees with its own file is worse than none" }
if ($carried -lt 100) { throw "the payload manifest has $carried entries; that is not the payload" }
"payload manifest: $($lines.Count) file(s), $bytes bytes" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
