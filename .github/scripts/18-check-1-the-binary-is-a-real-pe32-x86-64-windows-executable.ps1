$ErrorActionPreference = 'Stop'
# One window ships now. The older interface is still in the repository and is no
# longer built, so this check reads the executable the installer actually carries.
$exe = "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe"
if (-not (Test-Path $exe)) { throw "no exe at $exe" }
$bytes = [System.IO.File]::ReadAllBytes((Resolve-Path $exe))
$pe = [System.BitConverter]::ToInt32($bytes, 0x3C)
$sig = [System.Text.Encoding]::ASCII.GetString($bytes, $pe, 4)
$machine = [System.BitConverter]::ToUInt16($bytes, $pe + 4)
$magic = [System.BitConverter]::ToUInt16($bytes, $pe + 24)
if ($sig -ne "PE$([char]0)$([char]0)") { throw "not a PE file" }
if ($machine -ne 0x8664) { throw ("not x86-64: machine 0x{0:X}" -f $machine) }
if ($magic -ne 0x20b) { throw ("not PE32+: optional-header magic 0x{0:X}" -f $magic) }
$info = [System.Diagnostics.FileVersionInfo]::GetVersionInfo((Resolve-Path $exe).Path)
if ($info.FileVersion -ne $env:CONTINUUM_VERSION) {
  throw "the exe says version $($info.FileVersion); the build says $($env:CONTINUUM_VERSION)"
}
$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
$line = "shell: PE32+ x86-64, $((Get-Item $exe).Length) bytes, version $($info.FileVersion), sha256 $hash"
Write-Host $line
$line | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
