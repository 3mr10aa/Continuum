$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$upd = Join-Path $dir 'updates'
if (Test-Path $upd) { Remove-Item $upd -Recurse -Force }
Get-ChildItem -Path $dir -Recurse -File -Filter '*.log' | Remove-Item -Force -ErrorAction SilentlyContinue
$files = @(Get-ChildItem -Path $dir -Recurse -File -Force | Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) })
$bytes = ($files | Measure-Object -Property Length -Sum).Sum
# Hashed through a FileStream, not Get-FileHash. On 20 December Get-FileHash returned
# nothing for one file and the next line called .Hash on the null - the step died on
# "You cannot call a method on a null-valued expression" without saying which file.
# A file that cannot be read is now retried and then named, and a hash that never
# arrives stops the step here rather than travelling as a null.
function Get-Sha256([string]$path) {
  $fs = [System.IO.File]::Open($path, [System.IO.FileMode]::Open,
                               [System.IO.FileAccess]::Read,
                               [System.IO.FileShare]::ReadWrite)
  try {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return ([System.BitConverter]::ToString($sha.ComputeHash($fs)) -replace '-', '').ToLower() }
    finally { $sha.Dispose() }
  } finally { $fs.Dispose() }
}
# The failing case first, before the real measurement: a file held open for writing
# cannot be read, and the message has to carry its name. A hash step that dies on a
# null instead is exactly the defect this replaces.
$probe = Join-Path $env:TEMP 'hash-probe.locked'
Set-Content -Path $probe -Value 'x' -Encoding utf8NoBOM
$held = [System.IO.File]::Open($probe, [System.IO.FileMode]::Open,
                              [System.IO.FileAccess]::ReadWrite,
                              [System.IO.FileShare]::None)
try {
  $named = $false
  try { $null = Get-Sha256 $probe }
  catch { $named = $_.Exception.Message -like '*hash-probe.locked*' }
  if (-not $named) { throw 'a locked file was not named; the hash step can still die on a null' }
  Write-Host 'hash self-test: a locked file is named, not null'
} finally { $held.Dispose(); Remove-Item $probe -Force }
$lines = foreach ($f in $files) {
  $rel = $f.FullName.Substring($dir.Length + 1)
  $sha = $null
  for ($attempt = 1; $attempt -le 3 -and -not $sha; $attempt++) {
    try { $sha = Get-Sha256 $f.FullName }
    catch {
      if ($attempt -eq 3) { throw "cannot hash ${rel}: $($_.Exception.Message)" }
      Start-Sleep -Milliseconds 400
    }
  }
  if (-not $sha) { throw "no hash for $rel" }
  "{0}  {1}" -f $sha, $rel
}
$lines | Set-Content -Path (Join-Path $dir 'SHA256SUMS.txt') -Encoding utf8NoBOM
$zip = "out/Continuum-$env:CONTINUUM_VERSION-portable.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
[System.IO.Compression.ZipFile]::CreateFromDirectory($dir, (Resolve-Path 'out').Path + "\Continuum-$env:CONTINUUM_VERSION-portable.zip", [System.IO.Compression.CompressionLevel]::Optimal, $true)
$zi = Get-Item $zip
$zsha = Get-Sha256 $zi.FullName
if (-not $zsha) { throw "no hash for $($zi.Name)" }
Write-Host ("portable: {0} {1} bytes sha256 {2} from {3} file(s), {4} bytes" -f $zi.Name, $zi.Length, $zsha, $files.Count, $bytes)
if ($files.Count -lt 1000) { throw "the portable folder holds $($files.Count) files; that is not the app" }
"PORTABLE_ZIP=$zip" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
"PORTABLE_SHA=$zsha" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
"PORTABLE_SIZE=$($zi.Length)" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
"portable: $($zi.Name) $($zi.Length) bytes sha256 $zsha, $($files.Count) file(s)" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
