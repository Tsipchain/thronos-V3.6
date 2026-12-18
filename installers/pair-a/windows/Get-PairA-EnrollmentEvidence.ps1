#requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][ValidateSet('service','task')][string]$Kind,
    [Parameter(Mandatory=$true)][string]$Name
)
$ErrorActionPreference = 'Stop'
function Get-TextHash([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}
if ($Kind -eq 'service') {
    $s = Get-CimInstance Win32_Service | Where-Object { $_.Name -eq $Name }
    if (@($s).Count -ne 1) { throw 'Service not unique.' }
    $user = $s.StartName
    $definition = $s.PathName
} else {
    $s = Get-ScheduledTask -TaskName $Name
    if (@($s).Count -ne 1 -or @($s.Triggers | Where-Object { $_ }).Count -ne 0) { throw 'Demand-only task required.' }
    $user = $s.Principal.UserId
    $definition = Export-ScheduledTask -TaskName $Name
}
@{kind=$Kind; name=$Name; user=$user; definition_sha256=(Get-TextHash $definition)} | ConvertTo-Json -Compress
