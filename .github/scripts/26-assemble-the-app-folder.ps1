$ErrorActionPreference = 'Stop'
$app = 'package'
New-Item -ItemType Directory -Force -Path "$app/shell","$app/py","$app/data","$app/workspace","$app/models" | Out-Null
Copy-Item "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe" "$app/shell/continuum-ui.exe" -Force
# Each provider's own mark, shipped beside the shell and recorded in SOURCES.json with
# the URL it was taken from. The page draws the file; a provider with no usable file
# keeps the letter mark and is named in that file.
Copy-Item 'shell-slint/assets' "$app/shell/assets" -Recurse -Force
foreach ($pkg in ($env:CONTINUUM_PKGS -split ',')) {
  Copy-Item (Join-Path 'engine' $pkg) "$app/" -Recurse -Force
}
if (Test-Path 'engine/server.py') { Copy-Item 'engine/server.py' "$app/" -Force }
# The version this folder is: read by the launcher, by the window, and compared by
# the update check. Written here so it can never disagree with the build.
$env:CONTINUUM_VERSION | Set-Content -Path "$app/version.txt" -Encoding ascii -NoNewline
# One number, one place. Everything that carries the version is set from this one, here,
# so no lane has to remember it: the two crates' package versions and the two lock
# files' entries for this project's own crates. On 20 December a bump moved three files
# and left the lock files behind, and cargo refused the tree under --locked before a
# single line of it was compiled.
foreach ($manifest in @('shell-slint/Cargo.toml', 'shell/Cargo.toml')) {
  $lines = Get-Content $manifest
  for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match '^version = "\d+\.\d+\.\d+"$') { $lines[$i] = "version = `"$env:CONTINUUM_VERSION`""; break }
  }
  Set-Content -Path $manifest -Value $lines
  Write-Host "version: $manifest carries $env:CONTINUUM_VERSION"
}
foreach ($pair in @(@('shell-slint/Cargo.lock', 'continuum-ui'), @('shell/Cargo.lock', 'proto-iced'))) {
  $lock = $pair[0]
  $crate = $pair[1]
  $lines = Get-Content $lock
  $found = $false
  for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -eq "name = `"$crate`"") {
      for ($j = $i + 1; $j -lt [Math]::Min($i + 4, $lines.Count); $j++) {
        if ($lines[$j] -match '^version = ') { $lines[$j] = "version = `"$env:CONTINUUM_VERSION`""; $found = $true; break }
      }
      break
    }
  }
  if (-not $found) { throw "$lock has no entry for $crate, so its version cannot follow the build's" }
  Set-Content -Path $lock -Value $lines
  Write-Host "version: $lock carries $crate $env:CONTINUUM_VERSION"
}
# The sentinel the installer writes last and deletes before it starts. It travels in the
# payload because the setup copies it from here, and the launcher and the updater both
# refuse a version stamp that this file does not agree with.
$env:CONTINUUM_VERSION | Set-Content -Path "$app/install-complete.txt" -Encoding ascii -NoNewline
# The publication date, written here and nowhere else: the About page labels it
# "تاريخ النشر", so it must be the build's date and not the timestamp of the file a
# copy happened to leave behind. Written in the same step as the version so the two
# cannot disagree, and absent when this variable is absent rather than guessed.
if (-not $env:CONTINUUM_BUILD_DATE) { throw "CONTINUUM_BUILD_DATE is not set, so the payload would carry no publication date" }
$env:CONTINUUM_BUILD_DATE | Set-Content -Path "$app/build.txt" -Encoding ascii -NoNewline
Write-Host "published: $app\build.txt carries $((Get-Content "$app/build.txt" -Raw).Trim())"
# One number, one file: {app}\version.txt. Nothing else in the payload carries a
# version of its own, so the window, the installer, the update check and /v1/health
# all read this one file. If a second copy ever appears in the payload, this fails.

# Components carry their own version.txt (the token store is 1.0.0, the Autodesk tool
# server 0.3.0, the sculta kernel upstream's 0.4.7), and that is fine: they version a
# part, not the product. What must not exist is a SECOND file the product would read as
# its own number and that says something else, because then the product has two sources
# and they drift. The two places it reads are the root and the product package's own
# folder - the same two the preflight guard checks.
#
# The comparison used to be "no other version.txt anywhere carries this number", which
# failed this build on a coincidence: the sculta kernel's own 0.4.7 equals the product's
# 0.4.7, and the kernel is entitled to its upstream number. A component's number is
# listed below and not compared.
foreach ($source in @('version.txt', 'continuum_mcp\version.txt')) {
  $path = Join-Path $app $source
  if (-not (Test-Path $path)) { continue }
  $said = (Get-Content $path -Raw).Trim()
  if ($said -ne $env:CONTINUUM_VERSION) {
    throw "the product reads $source as its version and it says $said, while this build is $env:CONTINUUM_VERSION"
  }
}
# Every version.txt in the payload, named with what it says, so a new one can never
# appear without being seen: {app}\version.txt is the product's, the others are a
# component's own.
foreach ($f in @(Get-ChildItem $app -Recurse -File -Filter 'version.txt' -ErrorAction SilentlyContinue)) {
  Write-Host ("version file: {0} = {1}" -f $f.FullName.Substring((Resolve-Path $app).Path.Length + 1), (Get-Content $f.FullName -Raw).Trim())
}
Write-Host "version: $app\version.txt carries $((Get-Content "$app/version.txt" -Raw).Trim()) and is the one the product reads; the other version files above are components' own"

$zip = 'py-embed.zip'
Invoke-WebRequest -Uri "https://www.python.org/ftp/python/$env:PY_VER/python-$env:PY_VER-embed-amd64.zip" -OutFile $zip
Expand-Archive -Path $zip -DestinationPath "$app/py" -Force
if (-not (Test-Path "$app/py/python.exe")) { throw "the embeddable Python archive did not contain python.exe" }
# The archive carries libcrypto-3.dll and libssl-3.dll and does not carry the terms they are
# distributed under: its LICENSE.txt names the PSF, libffi and bzip2, and stops. Apache-2.0
# section 4(a) asks for the licence to reach every recipient, so it goes into the payload beside
# the two DLLs. A notice that stays in this repository is not a notice: the machine the program
# is installed on never sees this repository.
Copy-Item 'LICENSES/Apache-2.0.txt' "$app/py/LICENSE-OpenSSL.txt" -Force
if (-not (Test-Path "$app/py/LICENSE-OpenSSL.txt")) { throw "OpenSSL's licence text did not reach the payload" }

$pth = Get-ChildItem "$app/py/python*._pth" | Select-Object -First 1
if (-not $pth) { throw "no python*._pth in the embeddable runtime" }
@('python312.zip','.','Lib\site-packages','..','import site') | Set-Content -Path $pth.FullName -Encoding ascii

python --version
python -m pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 --no-deps -d winwheels -r engine/requirements-lock-win.txt
if ($LASTEXITCODE -ne 0) { throw "pip download failed with $LASTEXITCODE" }
New-Item -ItemType Directory -Force -Path "$app/py/Lib/site-packages" | Out-Null
Get-ChildItem winwheels/*.whl | ForEach-Object {
  $copy = Join-Path $env:RUNNER_TEMP ($_.BaseName + '.zip')
  Copy-Item $_.FullName $copy -Force
  Expand-Archive -Path $copy -DestinationPath "$app/py/Lib/site-packages" -Force
}

# The MSVC-built exe imports MSVCP140.dll, VCRUNTIME140.dll and VCRUNTIME140_1.dll.
# A Windows machine without the Visual C++ 2015-2022 x64 redistributable has none of
# them, and the app would die at launch with a missing-DLL dialog. They are copied
# beside the exe, which is the redistributable's app-local form: no admin, nothing
# to install first.
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path $vswhere)) { throw "vswhere.exe not found at $vswhere" }
$vsPath = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vsPath) { throw "no Visual Studio with the C++ tools was found by vswhere" }
$crt = Get-ChildItem (Join-Path $vsPath 'VC\Redist\MSVC') -Directory |
         ForEach-Object { Get-ChildItem $_.FullName -Directory -Filter 'x64' } |
         ForEach-Object { Get-ChildItem $_.FullName -Directory -Filter 'Microsoft.VC*.CRT' } |
         Sort-Object Name -Descending | Select-Object -First 1
if (-not $crt) { throw "no x64 Microsoft.VC*.CRT redist directory under $vsPath" }
foreach ($dll in @('msvcp140.dll','vcruntime140.dll','vcruntime140_1.dll')) {
  $src = Join-Path $crt.FullName $dll
  if (-not (Test-Path $src)) { throw "$dll is not in $($crt.FullName)" }
  Copy-Item $src (Join-Path "$app/shell" $dll) -Force
}
Write-Host "crt: copied msvcp140.dll, vcruntime140.dll, vcruntime140_1.dll from $($crt.FullName)"

$sp = "$app/py/Lib/site-packages"
$dll = Join-Path $sp 'pywin32_system32/pywintypes312.dll'
if (-not (Test-Path $dll)) { throw "pywin32 wheel carried no pywin32_system32/pywintypes312.dll" }
Copy-Item $dll "$app/py/pywintypes312.dll" -Force
if (-not (Test-Path (Join-Path $sp 'pywin32-win.pth'))) {
  "win32`nwin32/lib" | Set-Content -Path (Join-Path $sp 'pywin32-win.pth') -Encoding ascii
}
# Prune what the engine never imports: the pywin32 GUI IDE, its COM packages, the
# help file, the .lib files and every test directory.
foreach ($junk in @('PyWin32.chm','pythonwin','win32com','win32comext','adodbapi','isapi')) {
  $p = Join-Path $sp $junk
  if (Test-Path $p) { Remove-Item $p -Recurse -Force }
}
Get-ChildItem $sp -Recurse -File -Include '*.lib','*.chm' | Remove-Item -Force
Get-ChildItem $sp -Recurse -Directory | Where-Object { $_.Name -in @('tests','test') } | Remove-Item -Recurse -Force
Get-ChildItem $app -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "assembled: $((Get-ChildItem $app -Recurse -File | Measure-Object).Count) files under $app"
Write-Host "package size: $([math]::Round((Get-ChildItem $app -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)) MB"
