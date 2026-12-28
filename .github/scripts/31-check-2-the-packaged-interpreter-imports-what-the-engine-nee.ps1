$ErrorActionPreference = 'Stop'
$py = 'package/py/python.exe'
$probe = & $py -c "from mcp.server.fastmcp import FastMCP, Context; import mcp, pywintypes, win32api, win32con, win32job, jwt, continuum_mcp.server; print('runtime ok')" 2>&1
$text = ($probe | Out-String)
Write-Host $text
if ($LASTEXITCODE -ne 0) { throw "the packaged interpreter could not import the engine's modules (exit $LASTEXITCODE); the reason is above" }
# The version the engine reports, and the string the unified program stamps into
# every file it exports, against the one file that carries the number. An export
# that names a version this release does not have is worse than naming none.
$said = & $py -c "import continuum_mcp; from continuum_mcp.programs.unified.version import GENERATOR; print(continuum_mcp.__version__); print(GENERATOR)" 2>&1
$rc = $LASTEXITCODE
$lines = @($said | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
Write-Host ("engine says: " + ($lines -join ' | '))
if ($rc -ne 0) { throw "the engine could not say its own version (exit $rc); the reason is above" }
$fileVersion = (Get-Content 'package/version.txt' -Raw).Trim()
if ($lines[0] -ne $fileVersion) { throw "the engine reports version '$($lines[0])' where version.txt carries '$fileVersion'" }
if ($lines[1] -ne "continuum-unified $fileVersion") { throw "the unified program stamps '$($lines[1])' and the release is '$fileVersion'" }
"check 2: the packaged interpreter imports the MCP SDK, pywin32, jwt and the engine" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
"check 2: the engine reports $fileVersion and the unified program stamps 'continuum-unified $fileVersion', which is what version.txt carries" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
