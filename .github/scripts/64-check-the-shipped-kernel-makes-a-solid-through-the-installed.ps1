$ErrorActionPreference = 'Stop'
# The press-equivalent of «اعمل سوليد» on the build a person has: the app was opened the
# way the Start Menu shortcut opens it, so its engine inherited CONTINUUM_SCULTA from the
# launcher, and this posts a real plan ring to that engine's own /v1/solid. The module is
# not called directly anywhere in this step: what is proved is the installed build.
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$kernel = Join-Path $dir 'sculta\sculta.exe'
Write-Host ("kernel in the install folder: {0} present: {1}" -f $kernel, (Test-Path $kernel))
if (-not (Test-Path $kernel)) { throw "the installed folder has no sculta\sculta.exe, so the kernel did not travel in the payload" }
$kver = (Get-Content (Join-Path $dir 'sculta\version.txt') -Raw).Trim()
Write-Host ("kernel version file: {0}" -f $kver)
# Nothing on PATH: if the call works, it is the launcher's variable that resolved it.
$onPath = Get-Command sculta -ErrorAction SilentlyContinue
$onPathText = if ($onPath) { $onPath.Source } else { 'no' }
Write-Host ("sculta on PATH: {0}" -f $onPathText)
if ($onPath) { throw "a sculta is on PATH ($($onPath.Source)); this proof needs the payload's own binary and nothing else" }
$session = Join-Path $dir 'data\session.json'
if (-not (Test-Path $session)) { throw "no session file at $session, so the app is not running" }
$s = Get-Content $session -Raw | ConvertFrom-Json
# A real level ring: 6.0 m by 4.0 m, extruded 300 mm. Millimetres in, millimetres out.
$body = @{ points = @(@(0,0), @(6000,0), @(6000,4000), @(0,4000)); holes = @(); z0 = 0; z1 = 300 } | ConvertTo-Json -Depth 6
Write-Host ("POST {0}/v1/solid body: {1}" -f $s.endpoint, ($body -replace '\s+', ' '))
$r = Invoke-WebRequest -Uri "$($s.endpoint)/v1/solid" -Method Post -Body $body -ContentType 'application/json' -Headers @{ Authorization = "Bearer $($s.token)" } -UseBasicParsing -TimeoutSec 180
Write-Host ("POST /v1/solid -> {0}" -f $r.StatusCode)
if ($r.StatusCode -ne 200) { throw "the installed build answered /v1/solid with $($r.StatusCode): $($r.Content)" }
$j = $r.Content | ConvertFrom-Json
$verts = @($j.mesh.vertices).Count
$faces = @($j.mesh.faces).Count
$facts = @(
  "POST /v1/solid on the installed build -> 200",
  "ok=$($j.ok) units=$($j.units) verts=$verts faces=$faces",
  "part: volume_mm3=$($j.part.volume_mm3) watertight=$($j.part.watertight) genus=$($j.part.genus) non_manifold_edges=$($j.part.non_manifold_edges)",
  "features: wall_min=$($j.features.wall_min) wall_p01=$($j.features.wall_p01) wall_med=$($j.features.wall_med)",
  "elapsed_ms=$($j.elapsed_ms) warnings=$(@($j.warnings).Count) lint_findings=$(@($j.lint).Count)"
)
$facts | ForEach-Object { Write-Host $_; $_ | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8 }
if (-not $j.ok) { throw "the kernel refused the ring on the installed build" }
if ($j.units -ne 'mm') { throw "the solid came back in $($j.units), not mm: a thousand-fold error is the worst failure this path has" }
if ($verts -lt 8) { throw "the solid has $verts vertices, so nothing was built" }
if ($faces -lt 6) { throw "the solid has $faces faces, so nothing was built" }
if ([math]::Abs([double]$j.part.volume_mm3 - 7200000000.0) -gt 1.0) { throw "the box volume is $($j.part.volume_mm3) mm3; 6000 x 4000 x 300 is 7200000000" }
if (-not $j.part.watertight) { throw "the kernel says the solid is not watertight" }
if ($j.part.genus -ne 0) { throw "the kernel says genus $($j.part.genus) for a box" }
if (-not $j.features.wall_min) { throw "the kernel reported no wall measurement, so its checks did not run" }
# The measurement has to be a measurement, not a box that was filled in. A 300 mm
# wall on a ring of this size is a thickness in the hundreds of millimetres: a value
# outside that band is a check that ran and reported nonsense, which reads exactly
# like a check that passed.
$wall = [double]$j.features.wall_min
if ($wall -lt 50 -or $wall -gt 1200) {
  throw "the kernel reported wall_min $wall mm for a 300 mm ring, which is not a wall thickness this part can have"
}
"the shipped kernel built a watertight 6000x4000x300 solid through the installed build, with no sculta on PATH: CONTINUUM_SCULTA from the launcher resolved it" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
