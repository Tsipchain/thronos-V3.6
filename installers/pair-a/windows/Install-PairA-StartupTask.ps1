#requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$TaskName,
    [switch]$Apply
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'PairA-CheckAcl.ps1')
. (Join-Path $PSScriptRoot 'PairA-CheckPython.ps1')
try {
    if ($PSVersionTable.PSEdition -ne 'Desktop' -or $PSVersionTable.PSVersion.Major -ne 5) { throw 'Windows PowerShell 5 required.' }
    if ($TaskName -notmatch '^[A-Za-z0-9_.-]+$' -or $Python -match '["\r\n]' -or $Config -match '["\r\n]') { throw 'Invalid task parameters.' }
    Assert-PairPython $Python
    Assert-PairParents $Config
    Assert-PairProtectedPath $Config
    $boot = Join-Path $PSScriptRoot 'PairA-OPS1B-Boot.ps1'
    Assert-PairParents $boot
    Assert-PairProtectedPath (Join-Path $PSScriptRoot '..\..\..') -Recurse
    & $boot -Python $Python -Config $Config
    if ($LASTEXITCODE -ne 0) { throw 'Preflight failed.' }
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { throw 'Task already exists; review it separately.' }
    if (!$Apply) { Write-Output 'Preflight passed. Use -Apply to register the startup task.'; exit 0 }
    $exe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    Assert-PairParents $exe
    Assert-PairProtectedPath $exe
    $arguments = '-NoProfile -NonInteractive -File "' + $boot + '" -Python "' + $Python + '" -Config "' + $Config + '" -Apply'
    $action = New-ScheduledTaskAction -Execute $exe -Argument $arguments
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT60S'
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings | Out-Null
    Write-Output 'Startup task registered. No task was started.'
} catch {
    Write-Error 'Startup task registration blocked.'
    exit 1
}
