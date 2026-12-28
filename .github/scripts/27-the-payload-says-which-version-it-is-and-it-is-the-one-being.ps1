$ErrorActionPreference = 'Stop'
$f = 'package/version.txt'
if (-not (Test-Path $f)) { throw "the payload carries no $f, so the app would report an unknown version" }
$said = (Get-Content $f -Raw).Trim()
Write-Host "payload version.txt says '$said'; this build is '$env:CONTINUUM_VERSION'"
if ($said -ne $env:CONTINUUM_VERSION) { throw "the payload says '$said' and the build says '$env:CONTINUUM_VERSION'" }
foreach ($m in @('shell-slint/Cargo.toml', 'shell/Cargo.toml')) {
  $line = @(Get-Content $m | Where-Object { $_ -match '^version = "\d+\.\d+\.\d+"$' })[0]
  $v = $line.Substring(11).TrimEnd('"')
  Write-Host "$m says $v"
  if ($v -ne $env:CONTINUUM_VERSION) { throw "$m says $v and the build says $env:CONTINUUM_VERSION" }
}
"version: payload version.txt and both manifests carry $env:CONTINUUM_VERSION" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
