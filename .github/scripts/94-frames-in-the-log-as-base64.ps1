Get-ChildItem out/gate-*.png | ForEach-Object {
  $b = [Convert]::ToBase64String([IO.File]::ReadAllBytes($_.FullName))
  Write-Host ("FRAMEB64: {0} {1}" -f $_.Name, $b.Length)
  for ($i = 0; $i -lt $b.Length; $i += 600) { Write-Host ("FRAMEB64: " + $b.Substring($i, [Math]::Min(600, $b.Length - $i))) }
}
