$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
$ReleaseRoot = Join-Path $Root 'release'
$Stage = Join-Path $ReleaseRoot 'EchoBook-Windows'
$Zip = Join-Path $ReleaseRoot 'EchoBook-Windows-Portable.zip'

if (Test-Path $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
if (Test-Path $Zip) { Remove-Item -LiteralPath $Zip -Force }

New-Item -ItemType Directory -Force -Path (Join-Path $Stage 'engine') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Stage 'scripts') | Out-Null

$RootFiles = @('index.html', 'styles.css', 'app.js', 'README.md', 'PORTABLE-README.txt', 'start.ps1', 'Start-EchoBook.cmd')
foreach ($Name in $RootFiles) {
    Copy-Item -LiteralPath (Join-Path $Root $Name) -Destination (Join-Path $Stage $Name)
}

$EngineFiles = @('__init__.py', 'server.py', 'pipeline.py', 'demucs_runner.py', 'requirements.txt')
foreach ($Name in $EngineFiles) {
    Copy-Item -LiteralPath (Join-Path $Root "engine\$Name") -Destination (Join-Path $Stage "engine\$Name")
}

Copy-Item -LiteralPath (Join-Path $Root 'scripts\install-engine.ps1') -Destination (Join-Path $Stage 'scripts\install-engine.ps1')

Set-Content -LiteralPath (Join-Path $Stage 'VERSION.txt') -Encoding UTF8 -Value @(
    'EchoBook Windows portable installer'
    'Build date: 2026-07-22'
    'Workflow: local Demucs separation plus LRCLIB lyrics matching'
    'Excluded: songs, jobs, outputs, virtual environment, model cache'
)

Compress-Archive -LiteralPath $Stage -DestinationPath $Zip -CompressionLevel Optimal
$Size = [math]::Round((Get-Item -LiteralPath $Zip).Length / 1MB, 2)
Write-Host "Release created: $Zip ($Size MB)"
