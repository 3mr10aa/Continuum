$ErrorActionPreference = 'Stop'
$headers = @{ Authorization = "Bearer $env:GH_TOKEN"; Accept = 'application/vnd.github+json' }
$rels = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases?per_page=30"
$current = [version]$env:CONTINUUM_VERSION
$previous = $rels | Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^v\d+\.\d+\.\d+$' -and [version]$_.tag_name.Substring(1) -lt $current } |
  Sort-Object { [version]$_.tag_name.Substring(1) } -Descending | Select-Object -First 1
if (-not $previous) { Write-Host 'no earlier release, so there is nothing to repair from'; exit 0 }
$asset = $previous.assets | Where-Object { $_.name -like 'Continuum-Setup-*.exe' } | Select-Object -First 1
$dir = Join-Path $env:RUNNER_TEMP 'portable-repair'
if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
$prevSetup = Join-Path $env:RUNNER_TEMP $asset.name
curl.exe -sSL -o $prevSetup $asset.browser_download_url
if ($LASTEXITCODE -ne 0) { throw 'downloading the previous installer failed' }
$p = Start-Process -FilePath $prevSetup -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/DIR=$dir")
if (-not $p.WaitForExit(900000)) { throw 'installing the previous release into the temp folder did not finish' }
if ($p.ExitCode -ne 0) { throw "the previous release installed into $dir with exit $($p.ExitCode)" }
$before = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
Write-Host "portable repair: $dir holds $before"
Remove-Item (Join-Path $dir 'shell\continuum-ui.exe') -Force
Write-Host 'portable repair: shell\continuum-ui.exe is gone'

$feedArgs = @()
if (-not $env:PROOF_FEED -and $env:PROOF_FEED_DEFAULT) { $env:PROOF_FEED = $env:PROOF_FEED_DEFAULT }
if ($env:PROOF_FEED) { $feedArgs = @('-Feed', $env:PROOF_FEED) }
$argv = @('-NoProfile','-ExecutionPolicy','Bypass','-File',(Resolve-Path 'package/update.ps1').Path,'-AppDir',$dir,'-Apply','-Force','-PortableOnly','-Timeout','900') + $feedArgs
$out = & powershell @argv 2>&1
$code = $LASTEXITCODE
$out | ForEach-Object { Write-Host $_ }
if ($code -ne 10) { throw "the portable repair exited $code, expected 10" }
$after = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
if ($after -ne $env:CONTINUUM_VERSION) { throw "after the repair the folder says $after, not $($env:CONTINUUM_VERSION)" }
if (-not (Test-Path (Join-Path $dir 'shell\continuum-ui.exe'))) { throw 'the repair finished but shell\continuum-ui.exe is still gone' }
if (-not (Test-Path (Join-Path $dir 'install-complete.txt'))) { throw 'the repair finished but wrote no sentinel' }
Write-Host "portable repair: $dir now holds $after, the file is back, and the sentinel is there"
"portable repair: a deleted file put back from the zip, folder now $after, exit 10" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
