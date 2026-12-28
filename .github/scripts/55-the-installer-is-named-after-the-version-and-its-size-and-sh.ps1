$ErrorActionPreference = 'Stop'
$f = Get-ChildItem "out/Continuum-Setup-$env:CONTINUUM_VERSION.exe" -ErrorAction SilentlyContinue
if (-not $f) { throw "no out/Continuum-Setup-$env:CONTINUUM_VERSION.exe; the installer is not named after the version" }
$hash = (Get-FileHash $f.FullName -Algorithm SHA256).Hash.ToLower()
$line = "$($f.Name)  $($f.Length) bytes  sha256 $hash"
Write-Host $line
$line | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
