$ErrorActionPreference = 'Stop'
$facts = Get-Content (Join-Path $env:RUNNER_TEMP 'launch.json') -Raw | ConvertFrom-Json
$new = @($facts.after | Where-Object { $facts.before -notcontains $_ })
Write-Host ("console windows before: {0}; after: {1}; new: {2}" -f @($facts.before).Count, @($facts.after).Count, $new.Count)
# A count cannot be checked against a picture. Name them, so a frame that shows a
# console window can be matched to the window this step enumerated.
$facts.before | ForEach-Object { Write-Host ("  before: {0}" -f $_) }
$facts.after | ForEach-Object { Write-Host ("  after: {0}" -f $_) }
$new | ForEach-Object { Write-Host ("  new: {0}" -f $_) }
if ($new.Count -gt 0) { throw ("a console window appeared while the app started: " + ($new -join ' | ')) }
