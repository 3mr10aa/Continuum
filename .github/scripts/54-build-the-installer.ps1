# State the app wrote when a proof ran it from package, not payload. The setup has no
# line for it, so it leaves before the build; the install check compares the install
# against the payload manifest, which never listed it.
Remove-Item -Recurse -Force (Join-Path (Get-Location).Path 'package\conversations') -ErrorAction SilentlyContinue
& 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' "/DAppVersion=$env:CONTINUUM_VERSION" 'installer/continuum.iss'
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit $LASTEXITCODE" }
