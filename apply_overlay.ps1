param([Parameter(Mandatory=$true)][string]$RepositoryRoot)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path $RepositoryRoot).Path
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'

function Backup-Target([string]$Target) {
  if (Test-Path $Target) {
    $backup = "$Target.backup-$stamp"
    Copy-Item $Target $backup -Recurse -Force
    Write-Host "Backup: $backup"
  }
}

function Copy-Directory([string]$Source, [string]$Target) {
  if (-not (Test-Path $Source)) { throw "Overlay source directory is missing: $Source" }
  $parent = Split-Path $Target -Parent
  New-Item -ItemType Directory -Force -Path $parent | Out-Null
  Backup-Target $Target
  if (Test-Path $Target) { Remove-Item $Target -Recurse -Force }
  New-Item -ItemType Directory -Force -Path $Target | Out-Null
  Get-ChildItem -LiteralPath $Source -Force | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $Target -Recurse -Force
  }
  Write-Host "Updated directory: $Target"
}

function Copy-File([string]$Source, [string]$Target) {
  if (-not (Test-Path $Source -PathType Leaf)) { throw "Overlay source file is missing: $Source" }
  $parent = Split-Path $Target -Parent
  New-Item -ItemType Directory -Force -Path $parent | Out-Null
  Backup-Target $Target
  Copy-Item $Source $Target -Force
  Write-Host "Updated file: $Target"
}

$package = $PSScriptRoot
$overlay = Join-Path $package 'overlay'

# Runtime code and acceptance tests.
Copy-Directory (Join-Path $overlay 'continuum_mcp\engineering_platform') (Join-Path $root 'continuum_mcp\engineering_platform')
Copy-Directory (Join-Path $overlay 'tests\engineering_platform') (Join-Path $root 'tests\engineering_platform')

# Reproducible examples, data contracts and operator documentation.
Copy-Directory (Join-Path $overlay 'examples') (Join-Path $root 'examples')
Copy-Directory (Join-Path $package 'schemas') (Join-Path $root 'schemas')
Copy-Directory (Join-Path $package 'docs') (Join-Path $root 'docs')
Copy-File (Join-Path $package 'requirements-optional.txt') (Join-Path $root 'requirements-optional.txt')
Copy-File (Join-Path $package 'README_AR.md') (Join-Path $root 'README_AR.md')
Copy-File (Join-Path $package 'VERSION.json') (Join-Path $root 'VERSION.json')
Copy-File (Join-Path $package 'BUILD_REPORT.json') (Join-Path $root 'BUILD_REPORT.json')

Write-Host ''
Write-Host 'Overlay copied with timestamped backups.'
Write-Host 'The v0.8.0 baseline is not automatically promoted or certified.'
Write-Host 'Run from repository root:'
Write-Host '  python -m pytest -q tests/engineering_platform'
Write-Host '  python examples/v094_native_solid_demo.py'
Write-Host '  python examples/v095_parametric_architectural_demo.py --output-dir .\artifacts\parametric-demo'
Write-Host '  python examples/v095_seven_stage_bim_lifecycle_demo.py --output-dir .\artifacts\lifecycle-demo'
Write-Host 'Install optional native dependencies from requirements-optional.txt as required.'
