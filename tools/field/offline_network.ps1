param([string]$Processes = "")
$ProcessIds = @($Processes.Split(",") | Where-Object { $_ } | ForEach-Object { [int]$_ })
$ErrorActionPreference = 'Stop'
$adapters = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | ForEach-Object Name)
$routes = @(Get-NetRoute -ErrorAction Stop | Where-Object { $_.DestinationPrefix -in @('0.0.0.0/0','::/0') -and $_.State -ne 'Invalid' } | ForEach-Object InterfaceAlias)
$connections = @()
if ($ProcessIds) {
    $connections = @(Get-NetTCPConnection | Where-Object { $_.OwningProcess -in $ProcessIds -and $_.State -in @('Established','SynSent') } | Select-Object OwningProcess,RemoteAddress,RemotePort,State)
}
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
@{time=(Get-Date).ToUniversalTime().ToString('o'); active_physical=$adapters; default_routes=$routes; connections=$connections} | ConvertTo-Json -Depth 4 -Compress
