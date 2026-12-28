$ErrorActionPreference = 'Stop'
Get-ChildItem 'winwheels' -Filter 'ezdxf-*' | ForEach-Object { Write-Host ("wheel: " + $_.Name) }
Get-ChildItem 'winwheels' -Filter 'fonttools-*' | ForEach-Object { Write-Host ("wheel: " + $_.Name) }
$ft = @(Get-ChildItem 'winwheels' -Filter 'fonttools-*')
if ($ft.Count -ne 1) { throw "the lock pulled $($ft.Count) fonttools wheels; one is what it should be" }
if ($ft[0].Name -notmatch 'cp312-cp312-win_amd64') { throw "fonttools came as $($ft[0].Name), not the cp312-cp312-win_amd64 wheel" }
$py = 'package/py/python.exe'
$said = & $py -c "import ezdxf, fontTools; print('ezdxf', ezdxf.__version__); print('fonttools', fontTools.version)"
if ($LASTEXITCODE -ne 0) { throw "ezdxf does not import from the payload's own interpreter: $said" }
$lines = @($said | ForEach-Object { "$_" })
$lines | ForEach-Object { Write-Host $_; $_ | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8 }
"check: ezdxf and fonttools import from the payload's interpreter, and the wheel tags match the pin" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
