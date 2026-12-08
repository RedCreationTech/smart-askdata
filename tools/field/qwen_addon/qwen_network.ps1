param([string]$Processes = "")
$ErrorActionPreference = 'Stop'
$ids = @($Processes.Split(",") | Where-Object { $_ } | ForEach-Object { [int]$_ })
$list = @(Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId)
$missing = @($ids | Where-Object { $_ -notin $list.ProcessId })
if ($missing.Count -gt 0) { throw "A monitored service process is no longer running." }
$tracked = @($ids)
do {
    $children = @($list | Where-Object { $_.ParentProcessId -in $tracked -and $_.ProcessId -notin $tracked } | ForEach-Object { $_.ProcessId })
    $tracked += $children
} while ($children.Count -gt 0)
$raw = & (Join-Path $PSScriptRoot 'offline_network.ps1') -Processes ($tracked -join ',')
$sample = $raw | ConvertFrom-Json
$sample | Add-Member -NotePropertyName tracked_pids -NotePropertyValue $tracked
$sample | ConvertTo-Json -Depth 5 -Compress
