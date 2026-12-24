$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$updater = Join-Path $dir 'update.ps1'
if (-not (Test-Path $updater)) { throw "no updater at $updater, so the folder check cannot be run" }
$manifest = Join-Path $dir 'payload-manifest.txt'
if (-not (Test-Path $manifest)) { throw 'the installed folder carries no payload-manifest.txt, so there is nothing to check it against' }
# The file to move is taken from the manifest itself, not named here: a small one, so the
# proof costs nothing, and one that is certainly part of the payload.
$line = @(Get-Content -LiteralPath $manifest | Where-Object { $_.Length -gt 67 -and $_.Substring(66) -match '\.(txt|md|json)$' -and $_.Substring(66) -notmatch '^(version\.txt|install-complete\.txt)$' })[0]
if (-not $line) { throw 'the manifest lists no small file to move' }
$rel = $line.Substring(66)
$victim = Join-Path $dir $rel
if (-not (Test-Path -LiteralPath $victim)) { throw "the manifest lists $rel and it is not in the folder" }
$script:lastFolderCheck = ''
function Run-FolderCheck([string]$label) {
  $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $updater -AppDir $dir -CheckFolder 2>&1
  $code = $LASTEXITCODE
  $script:lastFolderCheck = (($out | Out-String).Trim())
  Write-Host ("{0}: exit {1} - {2}" -f $label, $code, $script:lastFolderCheck)
  return $code
}
$before = Run-FolderCheck 'the folder as installed'
if ($before -ne 0) { throw "the installed folder did not pass its own check before anything was moved (exit $before, expected 0)" }
$held = "$victim.held-by-the-proof"
Move-Item -LiteralPath $victim -Destination $held -Force
try {
  $missing = Run-FolderCheck 'one file moved out'
  if ($missing -ne 3) { throw "the folder check accepted a folder with $rel missing (exit $missing, expected 3): a check that cannot refuse proves nothing" }
  if (-not $script:lastFolderCheck.Contains($rel)) { throw "the folder check refused the folder but did not name $rel in its answer: a refusal that does not say which file is a number, not a reason" }
} finally {
  Move-Item -LiteralPath $held -Destination $victim -Force
}
$again = Run-FolderCheck 'the file put back'
if ($again -ne 0) { throw "the folder check did not pass again after the file was put back (exit $again, expected 0)" }
# A manifest that lists a bytecode cache must not refuse the folder once the
# interpreter has rewritten it: every build up to this one wrote those lines, and the
# app rewrites those files the first time it runs. One such line is added to the
# installed manifest, the file it names is changed, and the check must still answer 0.
$pyc = @(Get-ChildItem -LiteralPath $dir -Recurse -Filter '*.pyc' -File -ErrorAction SilentlyContinue | Select-Object -First 1)
if ($pyc.Count -eq 1) {
  $relPyc = $pyc[0].FullName.Substring($dir.Length + 1)
  $keptManifest = [System.IO.File]::ReadAllText($manifest)
  $keptPyc = [System.IO.File]::ReadAllBytes($pyc[0].FullName)
  try {
    [System.IO.File]::AppendAllText($manifest, ("{0}  {1}`r`n" -f ('0' * 64), $relPyc))
    [System.IO.File]::WriteAllBytes($pyc[0].FullName, ($keptPyc + [byte]0))
    $cache = Run-FolderCheck 'a manifest that lists a rewritten bytecode cache'
    if ($cache -ne 0) { throw "the folder check refused a whole install over $relPyc (exit $cache, expected 0): that file is Python's to write, not the setup's" }
  } finally {
    [System.IO.File]::WriteAllText($manifest, $keptManifest)
    [System.IO.File]::WriteAllBytes($pyc[0].FullName, $keptPyc)
  }
} else {
  Write-Host 'no .pyc in the installed folder, so the rewritten-cache case is not exercised here'
}
# And a folder it cannot check at all is not the same answer as a folder that passed:
# 0 means every file the payload lists is there and matches, so a missing manifest
# cannot also answer 0. Without this, "I could not look" and "I looked, it is fine"
# arrive at the caller as the same number.
$heldManifest = "$manifest.held-by-the-proof"
Move-Item -LiteralPath $manifest -Destination $heldManifest -Force
try {
  $unchecked = Run-FolderCheck 'no manifest to check against'
  if ($unchecked -ne 4) { throw "the folder check answered $unchecked for a folder it could not check (expected 4): 0 must mean it looked and the folder matched" }
  if (-not $script:lastFolderCheck.Contains('cannot be checked')) { throw "the folder check answered 4 without saying it could not check the folder: $($script:lastFolderCheck)" }
} finally {
  Move-Item -LiteralPath $heldManifest -Destination $manifest -Force
}
# A file the payload never carried used to be invisible to this check: it only asked "is every
# file the manifest lists there?". A stale file from an older build, or one someone put there,
# passed as part of the install.
$extraName = 'not-in-the-payload-proof.txt'
$extraPath = Join-Path $dir $extraName
try {
  Set-Content -LiteralPath $extraPath -Value 'a file the payload does not carry' -Encoding utf8
  $withExtra = Run-FolderCheck 'one file added to the folder'
  if ($withExtra -ne 3) { throw "the folder check accepted a folder with $extraName in it (exit $withExtra, expected 3): a check that cannot refuse proves nothing" }
  if (-not $script:lastFolderCheck.Contains($extraName)) { throw "the folder check refused the folder but did not name $extraName in its answer: a refusal that does not say which file is a number, not a reason" }
} finally {
  Remove-Item -LiteralPath $extraPath -Force -ErrorAction SilentlyContinue
}
# A manifest with no lines is not a folder that matches: it is a folder nothing can be said
# about. It used to answer 0, and the setup wrote install-complete.txt over it.
$keptForEmpty = [System.IO.File]::ReadAllText($manifest)
try {
  Set-Content -LiteralPath $manifest -Value @() -Encoding utf8
  $empty = Run-FolderCheck 'a manifest with no lines'
  if ($empty -ne 4) { throw "the folder check answered $empty for a manifest with 0 lines (expected 4): an empty manifest is not a folder that matches" }
  if (-not $script:lastFolderCheck.Contains('0 files')) { throw "the folder check refused the empty manifest without saying it lists 0 files: $($script:lastFolderCheck)" }
} finally {
  [System.IO.File]::WriteAllText($manifest, $keptForEmpty)
}
# A line nobody can read is a line the build did not write, and skipping it without a word is how
# a manifest that lost a line in the middle reads as a smaller payload that is complete.
$keptForTruncated = [System.IO.File]::ReadAllText($manifest)
try {
  [System.IO.File]::AppendAllText($manifest, ("abc`r`n"))
  $truncated = Run-FolderCheck 'a manifest carrying a line that is not one'
  if ($truncated -ne 3) { throw "the folder check accepted a manifest with a truncated line (exit $truncated, expected 3)" }
  if (-not $script:lastFolderCheck.Contains('is not a manifest line')) { throw "the folder check refused the truncated line without saying which line it was: $($script:lastFolderCheck)" }
} finally {
  [System.IO.File]::WriteAllText($manifest, $keptForTruncated)
}
$final = Run-FolderCheck 'the manifest put back'
if ($final -ne 0) { throw "the folder check did not pass again after the manifest was put back (exit $final, expected 0)" }
"folder check: passes the folder as installed, refuses one file missing (exit 3, named it), refuses a file the payload does not carry (exit 3, named it), refuses a manifest with 0 lines (exit 4, says 0 files), refuses a truncated line (exit 3, says which line), answers 4 rather than 0 for a folder it cannot check, and passes again" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
