# Windows PowerShell 5.1+; keep this file ASCII so a Git clone works in either code page.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
if ([Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE') -ne 'AMD64') {
    throw 'Run this installer in x64 PowerShell on x64 Windows.'
}
if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
    throw 'Install Microsoft App Installer (winget), then rerun this script.'
}
function Install-PackageId([string]$Id) {
    & winget.exe install --exact --id $Id --source winget
    # Winget can report UPDATE_NOT_APPLICABLE (0x8A15002B) or PACKAGE_ALREADY_INSTALLED (0x8A150061).
    if ($LASTEXITCODE -notin @(0, -1978335189, -1978335135)) {
        throw "winget failed for $Id (exit $LASTEXITCODE). Follow its message, then rerun."
    }
}
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' +
        [Environment]::GetEnvironmentVariable('Path','User') + ';' + $env:Path
}
$pyOK = $false
if (Get-Command py.exe -ErrorAction SilentlyContinue) {
    & py.exe -3.12 -c 'import sys;sys.exit(sys.maxsize <= 2**32 or sys.version_info[:2] != (3,12))'
    $pyOK = $LASTEXITCODE -eq 0
}
if (-not $pyOK) { Install-PackageId 'Python.Python.3.12' }
if (-not (Get-Command docker.exe -ErrorAction SilentlyContinue)) { Install-PackageId 'Docker.DockerDesktop' }
Install-PackageId 'Microsoft.VCRedist.2015+.x64'
Refresh-Path
function Test-Java21 {
    if (-not (Get-Command java.exe -ErrorAction SilentlyContinue)) { return $false }
    # java -version uses stderr, even on success. cmd handles it for Windows PowerShell 5.1.
    $line = (& cmd.exe /d /c 'java -version 2>&1') -join ' '
    return ($LASTEXITCODE -eq 0 -and $line -match 'version "21(?:[.+-]|")')
}
if (-not (Test-Java21)) {
    Install-PackageId 'EclipseAdoptium.Temurin.21.JDK'
    Refresh-Path
    if (-not (Test-Java21)) { throw 'Put the installed JDK 21 bin first on PATH, open a new PowerShell, and rerun.' }
}
if (-not (Get-Command py.exe -ErrorAction SilentlyContinue)) {
    throw 'Open a new PowerShell after Python setup and rerun Install.ps1.'
}
if (-not (Get-Command docker.exe -ErrorAction SilentlyContinue)) {
    throw 'Open Docker Desktop and a new PowerShell after setup, then rerun Install.ps1.'
}
function Test-LinuxEngine {
    $engine = & cmd.exe /d /c 'docker info --format "{{.OSType}}" 2>nul'
    return ($LASTEXITCODE -eq 0 -and $engine -eq 'linux')
}
if (-not (Test-LinuxEngine)) {
    $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if ((Test-Path $desktop) -and -not (Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $desktop
    }
    Write-Host 'Waiting for Docker Desktop. Complete its first-run screen if shown.'
    $deadline = (Get-Date).AddMinutes(3)
    while (-not (Test-LinuxEngine)) {
        if ((Get-Date) -ge $deadline) {
            throw 'Enable WSL 2 and the Docker Desktop Linux engine, then rerun Install.ps1. See tools/windows/README.md.'
        }
        Start-Sleep -Seconds 3
    }
}
& docker.exe compose version
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose v2 is required.' }
& py.exe -3.12 -X utf8 (Join-Path $PSScriptRoot 'field.py') install
exit $LASTEXITCODE
