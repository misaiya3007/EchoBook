$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
$Url = 'http://127.0.0.1:4173'

Set-Location $Root

if (-not (Test-Path $VenvPython)) {
    Write-Host 'First run: installing the local processing environment. Internet access is required.'
    & (Join-Path $Root 'scripts\install-engine.ps1')
}

try {
    $Existing = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 2 -ErrorAction Stop
    if ($Existing.service -eq 'ready') {
        Write-Host "EchoBook is already running at $Url"
        Start-Process $Url
        exit 0
    }
} catch {}

Write-Host "Starting EchoBook at $Url"
$Service = Start-Process -FilePath $VenvPython -ArgumentList '-B','-m','engine.server','--host','127.0.0.1','--port','4173' -WorkingDirectory $Root -NoNewWindow -PassThru
try {
    $Ready = $false
    for ($Attempt = 0; $Attempt -lt 30; $Attempt++) {
        Start-Sleep -Milliseconds 500
        try {
            $Health = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 2 -ErrorAction Stop
            if ($Health.engine_ready) { $Ready = $true; break }
        } catch {}
        if ($Service.HasExited) { break }
    }
    if (-not $Ready) { throw 'The local service did not start. Review the error message above.' }
    Start-Process $Url
    Write-Host 'The browser is open. Closing this window will stop the local service.'
    Wait-Process -Id $Service.Id
} finally {
    if ($Service -and -not $Service.HasExited) { Stop-Process -Id $Service.Id -Force }
}
