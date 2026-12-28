$ErrorActionPreference = 'Stop'
# The model's name arrives in the environment: a `${{ }}` expression is substituted into an inline
# script and never into a file, so this script is handed the value instead of quoting it.
$serves = (python .github/scripts/engine_serves.py "$env:CONTINUUM_TOOLCHOICE_MODEL").Trim()
Write-Host ("engine route for {0}: {1}" -f "$env:CONTINUUM_TOOLCHOICE_MODEL", $serves)
"serves=$serves" | Out-File -FilePath $env:GITHUB_OUTPUT -Append -Encoding utf8NoBOM
