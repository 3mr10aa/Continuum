# Packages the built DLL into the Automation appbundle layout:
#   CanonicalToRevit.bundle/PackageContents.xml
#   CanonicalToRevit.bundle/Contents/CanonicalToRevit.dll + .addin
$ErrorActionPreference = "Stop"
$root = Join-Path $PSScriptRoot "out\CanonicalToRevit.bundle"
Remove-Item -Recurse -Force (Join-Path $PSScriptRoot "out") -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force (Join-Path $root "Contents") | Out-Null
Copy-Item "$PSScriptRoot\PackageContents.xml" $root
Copy-Item "$PSScriptRoot\CanonicalToRevit.addin" "$root\Contents"
Copy-Item "$PSScriptRoot\bin\Release\net8.0-windows\CanonicalToRevit.dll" "$root\Contents"
# $root, not "$root\*". Measured on a real workitem (bc50f6812153442299465f761cd6b6b7,
# 11 Dec 2026): a package whose zip root holds PackageContents.xml directly fails with
#   System.IO.DirectoryNotFoundException: Could not find *.bundle in AppBundle
# and revitcoreconsole exits with code 4. Revit's core engine unpacks the package and looks for
# a *.bundle directory inside it, so the .bundle folder itself must be the top level of the zip.
Compress-Archive -Path $root -DestinationPath "$PSScriptRoot\CanonicalToRevit.zip" -Force
Write-Host "Built $PSScriptRoot\CanonicalToRevit.zip"
