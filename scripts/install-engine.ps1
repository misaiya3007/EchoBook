$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root '.venv'

function Find-Python {
    $Candidates = @(
        (Join-Path $Root '.runtime\python\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'),
        (Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe')
    )
    foreach ($Candidate in $Candidates) {
        if (Test-Path $Candidate) { return $Candidate }
    }
    $Command = Get-Command python -ErrorAction SilentlyContinue
    if ($Command -and $Command.Source -notlike '*WindowsApps*') { return $Command.Source }
    return $null
}

$Python = Find-Python
if (-not $Python) {
    $Winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $Winget) {
        throw 'Python and winget were not found. Install 64-bit Python 3.11 from https://www.python.org/downloads/ and run again.'
    }
    Write-Host 'Python was not found. Installing per-user Python 3.11 with winget...'
    & $Winget.Source install --id Python.Python.3.11 --exact --scope user --accept-package-agreements --accept-source-agreements
    $Python = Find-Python
    if (-not $Python) { throw 'Python was installed but is not visible yet. Reopen this launcher.' }
}

Write-Host '1/5 Creating an isolated runtime'
if (-not (Test-Path $Venv)) { & $Python -m venv $Venv }
$VenvPython = Join-Path $Venv 'Scripts\python.exe'

Write-Host '2/5 Updating Python packaging tools'
& $VenvPython -m pip install --upgrade pip wheel 'setuptools<82'

$HasNvidia = [bool](Get-Command nvidia-smi -ErrorAction SilentlyContinue)
if ($HasNvidia) {
    Write-Host '3/5 NVIDIA GPU found; installing the CUDA 12.8 runtime'
    & $VenvPython -m pip install torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128
} else {
    Write-Host '3/5 NVIDIA GPU not found; installing the CPU runtime'
    & $VenvPython -m pip install torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cpu
}

Write-Host '4/5 Installing Demucs and local FFmpeg'
& $VenvPython -m pip install -r (Join-Path $Root 'engine\requirements.txt')
$BinDir = Join-Path $Root 'engine\bin'
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
& $VenvPython -c "import imageio_ffmpeg,shutil,pathlib; shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), pathlib.Path(r'$BinDir')/'ffmpeg.exe')"

$DemucsDir = Join-Path $Root 'models\torch\hub\checkpoints'
$DemucsModel = Join-Path $DemucsDir '955717e8-8726e21a.th'
New-Item -ItemType Directory -Force -Path $DemucsDir | Out-Null
if (-not (Test-Path $DemucsModel)) {
    Write-Host 'Downloading the Demucs htdemucs model (about 80 MB)'
    $ModelUrl = 'https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th'
    $Curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($Curl) {
        & $Curl.Source -L --fail --retry 5 --retry-delay 2 --output $DemucsModel $ModelUrl
    } else {
        Invoke-WebRequest -Uri $ModelUrl -OutFile $DemucsModel
    }
}

Write-Host '5/5 Verifying the separation engine'
& $VenvPython -c "import torch,demucs,soundfile; print('CUDA:', torch.cuda.is_available()); print('GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU'); print('Separation engine: ready')"

Write-Host ''
Write-Host 'Installation completed. Audio remains local; only track metadata is used for online lyrics matching.'
