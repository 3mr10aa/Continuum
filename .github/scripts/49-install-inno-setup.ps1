if (-not (Test-Path 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe')) {
  choco install innosetup -y --no-progress
}
if (-not (Test-Path 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe')) { throw "ISCC.exe is still missing after the install" }
$v = (Get-Item 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe').VersionInfo.ProductVersion
Write-Host "Inno Setup $v"
