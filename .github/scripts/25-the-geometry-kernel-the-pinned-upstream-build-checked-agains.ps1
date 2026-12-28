$ErrorActionPreference = 'Stop'
# Sculta is the polyhedral kernel behind «اعمل سوليد». It is driven as an external
# program, so it has to travel in the payload rather than be expected on PATH. One
# upstream release is pinned, by URL and by digest: a different file is a different
# kernel, and the digest is the only thing that proves the packaged file is the one
# that was tested. See native/sculta/SOURCE.md for the licence obligation.
$url  = 'https://github.com/wrong-nebula/sculta/releases/download/v0.4.7/sculta-windows-x86_64.zip'
$want = 'e3219806d314595138a8cba5ab9cbee6c8dc3f2d212ceaa5bbff75808eb30eea'
$zip  = Join-Path $env:RUNNER_TEMP 'sculta-windows-x86_64.zip'
Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
$got = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
Write-Host "kernel: $url"
Write-Host "kernel: sha256 $got"
if ($got -ne $want) { throw "the downloaded kernel is not the pinned build: sha256 $got, pinned $want" }
New-Item -ItemType Directory -Force -Path 'package/sculta' | Out-Null
Expand-Archive -Path $zip -DestinationPath 'package/sculta' -Force
if (-not (Test-Path 'package/sculta/sculta.exe')) { throw "the kernel archive did not contain sculta.exe" }
# The version the payload ships, written as a file so the About page reads it instead of
# repeating a literal that can drift away from the pin above.
'0.4.7' | Set-Content -Path 'package/sculta/version.txt' -Encoding ascii -NoNewline
Copy-Item 'native/sculta/LICENSE' 'package/sculta/LICENSE' -Force
Copy-Item 'native/sculta/SOURCE.md' 'package/sculta/SOURCE.md' -Force
# The binary has to run on this machine, or it is a file rather than a kernel.
$said = (& 'package/sculta/sculta.exe' --version) 2>&1 | Out-String
Write-Host "kernel says: $($said.Trim())"
if ($said -notmatch '0\.4\.7') { throw "the kernel did not report version 0.4.7: $said" }
$kexe = Get-Item 'package/sculta/sculta.exe'
$khash = (Get-FileHash $kexe -Algorithm SHA256).Hash.ToLower()
$kline = "kernel: sculta.exe $($kexe.Length) bytes, sha256 $khash, version $($said.Trim()), GPL-3.0-or-later, upstream v0.4.7 (72f85d5)"
Write-Host $kline
$kline | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
