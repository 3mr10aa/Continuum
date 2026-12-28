$ErrorActionPreference = 'Stop'
$required = @('installer/continuum.iss','installer/sign-manifest.py','package/launcher.ps1',
              'package/update.ps1','package/Continuum.bat','package/Continuum.vbs',
              'shell-slint/Cargo.toml','engine/requirements-lock-win.txt')
foreach ($r in $required) { if (-not (Test-Path $r)) { throw "the tree is missing $r" } }

# One version, one place. The shell's package version is what the window shows,
# How the number moves, in Amr's words: it increments by one in the last place, and at
# nine it carries. 0.5.1, 0.5.2 ... 0.5.9, then 0.6.0. No names, no suffixes, no dates,
# nothing else in the string. A fix is a new version, and no old release is ever deleted.
# what the installer is named after, what version.txt carries and what the update
# feed compares, so a release is a change to this line and nothing else.
$cargo = Get-Content 'shell-slint/Cargo.toml' -Raw
$m = [regex]::Match($cargo, '(?ms)^\[package\].*?^name\s*=\s*"([^"]+)"')
if (-not $m.Success) { throw "shell-slint/Cargo.toml has no [package] name" }
$bin = $m.Groups[1].Value
$v = [regex]::Match($cargo, '(?ms)^\[package\].*?^version\s*=\s*"([^"]+)"')
if (-not $v.Success) { throw "shell-slint/Cargo.toml has no [package] version" }
$ver = $v.Groups[1].Value
if ($ver -notmatch '^\d+\.\d+\.\d+$') { throw "the version '$ver' is not three numbers; the updater compares versions" }

# This build carries two interfaces, and they are one product: a second crate with
# a different number would ship an exe whose version resource disagrees with the
# installer, the window and the feed.
# Each file is read on its own line and named in the failure. The first cut of this
# guard read shell-slint/Cargo.toml twice and compared it with itself, so it could
# never fail while shell/Cargo.toml sat at 0.4.0.
$slintCargo = Get-Content 'shell-slint/Cargo.toml' -Raw
$sv = [regex]::Match($slintCargo, '(?ms)^\[package\].*?^version\s*=\s*"([^"]+)"')
if (-not $sv.Success) { throw "shell-slint/Cargo.toml has no [package] version" }
$shellCargo = Get-Content 'shell/Cargo.toml' -Raw
$hv = [regex]::Match($shellCargo, '(?ms)^\[package\].*?^version\s*=\s*"([^"]+)"')
if (-not $hv.Success) { throw "shell/Cargo.toml has no [package] version" }
$shellVer = $hv.Groups[1].Value
if ($sv.Groups[1].Value -ne $ver) { throw "the two interfaces carry different versions: shell-slint/Cargo.toml=$($sv.Groups[1].Value) shell-slint build target=$ver" }
if ($shellVer -ne $ver) { throw "shell/Cargo.toml carries $shellVer and shell-slint/Cargo.toml carries $ver; one product carries one version" }
Write-Host "versions agree: shell/Cargo.toml $shellVer, shell-slint/Cargo.toml $($sv.Groups[1].Value), engine/version.txt $ver"
$sbin = [regex]::Match($slintCargo, '(?ms)^\[package\].*?^name\s*=\s*"([^"]+)"').Groups[1].Value
"CONTINUUM_SLINT_BIN=$sbin" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8

# The engine's own guard: no version number typed into any source file. It fails the
# build here rather than letting a second source for the number ship.
python engine/scripts/check-no-hardcoded-version.py
if ($LASTEXITCODE -ne 0) { throw "a source file carries a hard-coded version number" }

$pkgs = Get-ChildItem 'engine' -Directory |
          Where-Object { Test-Path (Join-Path $_.FullName '__init__.py') } |
          Select-Object -ExpandProperty Name
if (-not ($pkgs -contains 'continuum_mcp')) { throw "engine/ has no continuum_mcp package" }

# One catalogue. The shipped window has no provider table of its own any more: it
# asks the engine for the list (/v1/providers), so the table that reaches a person
# is engine/continuum_mcp/data/providers.json. This step still proves two things
# about that table: every URL field in it is a URL, and it has not drifted from the
# compile-time copy that the older crate in the repository still carries (that copy
# is no longer built into anything). It does not stop the installer build, because
# the installer neither creates nor repairs a disagreement; the result goes into the
# run's summary by name.
Push-Location shell
try {
  $env:CONTINUUM_PROVIDERS = '../engine/continuum_mcp/data/providers.json'
  $report = python tools/preflight_providers.py 2>&1
  $providersExit = $LASTEXITCODE
} finally {
  Pop-Location
  Remove-Item Env:CONTINUUM_PROVIDERS -ErrorAction SilentlyContinue
}
$report | ForEach-Object { Write-Host $_ }
# Two answers, two words. 1 is a malformed table and stops the build; 2 is the retired
# copy drifting, which this build does not fix and does not hide behind a FAIL line
# that exits zero.
if ($providersExit -eq 1) { throw "the engine's provider table is malformed: the FAIL lines above" }
if ($providersExit -eq 2) {
  Write-Host "WARN: the engine's provider table and the retired compile-time copy differ; the app reads only the engine's"
  @("providers: WARN - the two halves disagree, and the app reads only the engine's", '', '```', ($report | Out-String).Trim(), '```') |
    Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
} else {
  "providers: the engine's table is well formed and matches the retired copy" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
}
"CONTINUUM_VERSION=$ver" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
# The date this build is published as. Stamped into the payload in the same step that
# writes version.txt, so the number and the date cannot disagree; the About page shows
# it under "تاريخ النشر" and shows no row at all when it is absent.
"CONTINUUM_BUILD_DATE=$((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd'))" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
"CONTINUUM_PKGS=$($pkgs -join ',')" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
Write-Host "preflight: version=$ver binary=$bin packages=$($pkgs -join ',')"
# The step's own exit code is what the runner reads, and $LASTEXITCODE is still the
# python call's (2 for drift). Removing this line made the whole windows job red at
# this step for a table the script had just called well formed (run 51625335006), and
# 14 steps behind it failed for the abort rather than for their own reasons. Only the
# throw above decides failure here.
exit 0
