# Check-AutodeskHeadless.ps1
# Read-only probe: finds the headless / batch entry points of Autodesk products on this machine.
# Changes nothing, needs no admin, launches no Autodesk product.
# Exit codes: 0 = at least one entry point found, 3 = none found, 1 = the probe itself failed.

$ErrorActionPreference = 'Stop'
$script:lines = New-Object System.Collections.Generic.List[string]

function Say([string]$text) {
    Write-Host $text
    $script:lines.Add($text)
}

try {
    Say '== Autodesk headless entry-point probe =='
    Say ("Machine : {0}" -f $env:COMPUTERNAME)
    Say ("User    : {0}" -f $env:USERNAME)
    Say ("When    : {0}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
    Say ''

    $roots = @(@($env:ProgramFiles, ${env:ProgramFiles(x86)}) | Where-Object { $_ -and (Test-Path $_) })
    if ($roots.Count -eq 0) {
        throw 'No Program Files folder found. This does not look like a normal Windows install.'
    }

    $patterns = @(
        [pscustomobject]@{ Product = 'AutoCAD';      Entry = 'accoreconsole.exe (core console, headless)'; Rel = 'Autodesk\AutoCAD *\accoreconsole.exe' },
        [pscustomobject]@{ Product = 'Civil 3D';     Entry = 'accoreconsole.exe (core console, headless)'; Rel = 'Autodesk\Civil 3D *\accoreconsole.exe' },
        [pscustomobject]@{ Product = '3ds Max';      Entry = '3dsmaxbatch.exe (batch host)';                Rel = 'Autodesk\3ds Max *\3dsmaxbatch.exe' },
        [pscustomobject]@{ Product = '3ds Max';      Entry = '3dsmax.exe (desktop app)';                   Rel = 'Autodesk\3ds Max *\3dsmax.exe' },
        [pscustomobject]@{ Product = 'Maya';         Entry = 'mayabatch.exe (batch host)';                 Rel = 'Autodesk\Maya*\bin\mayabatch.exe' },
        [pscustomobject]@{ Product = 'Maya';         Entry = 'mayapy.exe (standalone Python)';             Rel = 'Autodesk\Maya*\bin\mayapy.exe' },
        [pscustomobject]@{ Product = 'Maya';         Entry = 'Render.exe (command line renderer)';        Rel = 'Autodesk\Maya*\bin\Render.exe' },
        [pscustomobject]@{ Product = 'Revit';        Entry = 'Revit.exe (desktop app only)';              Rel = 'Autodesk\Revit *\Revit.exe' },
        [pscustomobject]@{ Product = 'Inventor';     Entry = 'Inventor.exe (desktop app)';                 Rel = 'Autodesk\Inventor *\Bin\Inventor.exe' },
        [pscustomobject]@{ Product = 'Inventor';     Entry = 'InventorServer.exe (headless, if present)';  Rel = 'Autodesk\Inventor *\Bin\InventorServer.exe' },
        [pscustomobject]@{ Product = 'Inventor';     Entry = 'Autodesk.Inventor.Interop.dll (COM interop for Apprentice/Inventor API)'; Rel = 'Autodesk\Inventor *\Bin\Autodesk.Inventor.Interop.dll' },
        [pscustomobject]@{ Product = 'Inventor Task Scheduler'; Entry = 'Task Scheduler (wildcard match)';   Rel = 'Autodesk\Inventor *\Bin\*TaskScheduler*.exe' },
        [pscustomobject]@{ Product = 'Revit Batch Processor';   Entry = 'BatchRvt (third party, if installed)'; Rel = 'Revit Batch Processor*\BatchRvt*.exe' },
        [pscustomobject]@{ Product = 'Revit Batch Processor';   Entry = 'BatchRvt (third party, if installed)'; Rel = 'BIM One*\BatchRvt*.exe' }
    )

    $found = New-Object System.Collections.Generic.List[object]

    foreach ($p in $patterns) {
        $hits = @()
        foreach ($r in $roots) {
            $full = Join-Path $r $p.Rel
            $hits += @(Get-Item -Path $full -ErrorAction SilentlyContinue)
        }
        if ($hits.Count -gt 0) {
            foreach ($h in $hits) {
                $found.Add([pscustomobject]@{ Product = $p.Product; Entry = $p.Entry; Path = $h.FullName })
            }
        }
        else {
            Say ("MISSING : {0} - {1}" -f $p.Product, $p.Entry)
        }
    }

    # Fusion 360 installs per user, not in Program Files.
    $fusionHits = @(Get-Item -Path (Join-Path $env:LOCALAPPDATA 'Autodesk\webdeploy\production\*\Fusion360.exe') -ErrorAction SilentlyContinue)
    if ($fusionHits.Count -gt 0) {
        foreach ($h in $fusionHits) {
            $found.Add([pscustomobject]@{ Product = 'Fusion 360'; Entry = 'Fusion360.exe (desktop app only)'; Path = $h.FullName })
        }
    }
    else {
        Say 'MISSING : Fusion 360 - Fusion360.exe (desktop app only)'
    }

    # pyRevit is a command, not an install folder.
    $pyrevit = Get-Command 'pyrevit' -ErrorAction SilentlyContinue
    if ($pyrevit) {
        $found.Add([pscustomobject]@{ Product = 'Revit'; Entry = 'pyrevit CLI (third party, on PATH)'; Path = $pyrevit.Source })
    }
    else {
        Say 'MISSING : Revit - pyrevit CLI (third party, on PATH)'
    }

    Say ''
    Say '-- Entry points found --'
    if ($found.Count -eq 0) {
        Say '  none'
    }
    else {
        foreach ($f in ($found | Sort-Object Product, Entry)) {
            Say ("  {0} | {1}`n      {2}" -f $f.Product, $f.Entry, $f.Path)
        }
    }

    Say ''
    Say '-- Autodesk products registered with Windows --'
    $uninstallKeys = @(
        'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    )
    $apps = @()
    foreach ($k in $uninstallKeys) {
        $apps += @(Get-ItemProperty -Path $k -ErrorAction SilentlyContinue |
            Where-Object { $_.DisplayName -like '*Autodesk*' } |
            Select-Object DisplayName, DisplayVersion, InstallLocation)
    }
    if ($apps.Count -eq 0) {
        Say '  none found in the registry'
    }
    else {
        foreach ($a in ($apps | Sort-Object DisplayName -Unique)) {
            Say ("  {0}  [{1}]  {2}" -f $a.DisplayName, $a.DisplayVersion, $a.InstallLocation)
        }
    }

    Say ''
    if ($found.Count -eq 0) {
        Say 'RESULT: no headless entry point found. Either no Autodesk product is installed here, or it is installed somewhere non-standard.'
        Say 'RESULT: nothing was launched and nothing was changed.'
        $code = 3
    }
    else {
        Say ("RESULT: {0} entry point(s) found. Nothing was launched and nothing was changed." -f $found.Count)
        $code = 0
    }

    $logPath = Join-Path $env:TEMP 'autodesk-headless-probe.txt'
    Set-Content -Path $logPath -Value $script:lines -Encoding UTF8
    Write-Host ''
    Write-Host ("Log written to: {0}" -f $logPath)
    exit $code
}
catch {
    Write-Host ''
    Write-Host ("PROBE FAILED: {0}" -f $_.Exception.Message)
    Write-Host 'Nothing was launched and nothing was changed.'
    exit 1
}
