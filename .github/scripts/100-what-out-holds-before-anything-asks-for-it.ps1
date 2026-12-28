if (-not (Test-Path 'out')) {
  Write-Host "out/ does not exist: nothing in this run reached the step that writes it"
  "out/ does not exist in this run" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
  return
}
$files = @(Get-ChildItem 'out' -File -ErrorAction SilentlyContinue)
$mb = [math]::Round((($files | Measure-Object Length -Sum).Sum) / 1MB, 1)
Write-Host ("out/ holds {0} file(s), {1} MB" -f $files.Count, $mb)
foreach ($f in $files) { Write-Host ("  {0}  {1} bytes" -f $f.Name, $f.Length) }
("out/ holds {0} file(s), {1} MB: {2}" -f $files.Count, $mb, (($files | ForEach-Object { $_.Name }) -join ', ')) |
  Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
