$ErrorActionPreference = 'Stop'
$need = @('about-*.png','core-*.png','keys-*.png','settings-*.png','chat-*.png','arena-*.png','storage-list-*.png')
$missing = @()
foreach ($pattern in $need) {
  $found = @(Get-ChildItem -Path 'out' -Filter $pattern -ErrorAction SilentlyContinue)
  if ($found.Count -eq 0) { $missing += $pattern; Write-Host ("missing: {0}" -f $pattern); continue }
  Write-Host ("{0}: {1} file(s), {2} bytes" -f $pattern, $found.Count, (($found | Measure-Object Length -Sum).Sum))
}
if ($missing.Count -gt 0) {
  $line = "evidence gap: no " + ($missing -join ', no ') + " in the artifact; the installer is built and unaffected"
  Write-Host $line
  $line | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
} else {
  "evidence: every picture the artifact must carry is there" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
