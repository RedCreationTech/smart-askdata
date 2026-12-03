$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$media = Join-Path $root 'offline'
$identity = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"{0}"' -f $PSCommandPath))
    exit $p.ExitCode
}
$logDir = Join-Path $root 'run'
New-Item -Type Directory -Force $logDir | Out-Null
Start-Transcript -Path (Join-Path $logDir 'prerequisites.log') -Append
try {
    $reboot = $false
    foreach ($feature in @('Microsoft-Windows-Subsystem-Linux','VirtualMachinePlatform')) {
        $state = (Get-WindowsOptionalFeature -Online -FeatureName $feature).State
        if ($state -ne 'Enabled') {
            $enabled = Enable-WindowsOptionalFeature -Online -FeatureName $feature -All -NoRestart -LimitAccess
            $reboot = $reboot -or $enabled.RestartNeeded
        }
    }
    if ($reboot) { Write-Host 'Restart Windows and run the same command again.'; exit 3010 }
    $wslText = ((& wsl.exe --version 2>$null) -join ' ') -replace [char]0, ""
    $found = [regex]::Match($wslText, '\d+\.\d+\.\d+(?:\.\d+)?')
    if ($LASTEXITCODE -ne 0 -or -not $found.Success -or [version]$found.Value -lt [version]'2.1.5') {
        $p = Start-Process msiexec.exe -ArgumentList @('/i',('"{0}"' -f (Join-Path $media 'wsl-x64.msi')),'/quiet','/norestart') -PassThru -Wait
        if ($p.ExitCode -ne 0) { exit $p.ExitCode }
    }
    $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (-not (Test-Path $desktop)) {
        $p = Start-Process (Join-Path $media 'Docker Desktop Installer.exe') -ArgumentList @('install','--backend=wsl-2') -PassThru -Wait
        if ($p.ExitCode -ne 0) { exit $p.ExitCode }
    }
} finally { Stop-Transcript }
