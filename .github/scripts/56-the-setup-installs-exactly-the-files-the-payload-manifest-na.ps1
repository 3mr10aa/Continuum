$ErrorActionPreference = 'Stop'
$manifest = @(Get-Content 'installer/payload-manifest.txt' | Where-Object { $_ -match '^[0-9a-f]{64}  ' })
if ($manifest.Count -lt 100) { throw "the manifest holds $($manifest.Count) entries; that is not the payload" }
$listed = @{}
foreach ($line in $manifest) {
  $rel = ($line -replace '^[0-9a-f]{64}  ', '') -replace '\\', '/'
  $listed[$rel] = $true
}
$root = (Resolve-Path 'package').Path
$installed = @{}
foreach ($line in Get-Content 'installer/continuum.iss') {
  $m = [regex]::Match($line, '^\s*Source:\s*"\.\.\\package\\(.+?)";\s*DestDir:\s*"\{app\}([^"]*)"')
  if (-not $m.Success) { continue }
  $pattern = $m.Groups[1].Value
  $dir = Split-Path -Parent $pattern
  $leaf = Split-Path -Leaf $pattern
  $base = if ($dir) { Join-Path $root $dir } else { $root }
  if (-not (Test-Path $base)) { continue }
  $items = if ($pattern.EndsWith('*')) { Get-ChildItem -Path $base -Filter $leaf -Recurse -File }
           else { Get-ChildItem -Path $base -Filter $leaf -File }
  foreach ($f in $items) {
    $rel = $f.FullName.Substring($root.Length).TrimStart('\') -replace '\\', '/'
    $installed[$rel] = $true
  }
}
# The exception below is exactly two kinds of file and it stays that way: Python's
# bytecode caches, and the setup's own install-complete.txt. A third kind is a
# decision for whoever makes it, never a quiet addition - widen this and the check
# stops catching the next README.txt.
# Two kinds of file are not payload, and both were generated after the manifest was
# written: Python's own bytecode caches, created when the build runs the payload to
# photograph it, and install-complete.txt, which the setup itself writes at the end of
# an install (continuum.iss: SaveStringToFile('{app}\install-complete.txt')). They are
# dropped from both sides by what they are, not by a list of names: a cache and the
# setup's own marker can never be payload.
foreach ($k in @($listed.Keys)) {
  if ($k -like '*__pycache__/*' -or $k -like '*.pyc') { $listed.Remove($k) }
}
foreach ($k in @($installed.Keys)) {
  if ($k -like '*__pycache__/*' -or $k -like '*.pyc' -or $k -eq 'install-complete.txt') { $installed.Remove($k) }
}
$missing = @($listed.Keys | Where-Object { -not $installed.ContainsKey($_) } | Sort-Object)
$extra = @($installed.Keys | Where-Object { -not $listed.ContainsKey($_) } | Sort-Object)
Write-Host ("payload manifest: {0} file(s); the setup installs {1} file(s)" -f $listed.Count, $installed.Count)
if ($missing.Count -gt 0) {
  Write-Host "in the manifest and not installed:"
  $missing | Select-Object -First 40 | ForEach-Object { Write-Host "  $_" }
}
if ($extra.Count -gt 0) {
  Write-Host "installed and not in the manifest:"
  $extra | Select-Object -First 40 | ForEach-Object { Write-Host "  $_" }
}
if ($missing.Count -gt 0 -or $extra.Count -gt 0) {
  throw "the setup and the payload manifest disagree about $($missing.Count + $extra.Count) file(s)"
}
# The setup also installs four files from the repository root, and they can never be
# in a manifest of package\. Proved present here, so a missing one is a clear failure
# and not a silent gap.
foreach ($f in @('LICENSE', 'NOTICE', 'CREDITS.md', 'installer/payload-manifest.txt')) {
  if (-not (Test-Path $f)) { throw "the setup installs $f and the tree does not carry it" }
  Write-Host "  the setup also installs $f"
}
Write-Host 'the setup installs exactly the files the manifest names'
