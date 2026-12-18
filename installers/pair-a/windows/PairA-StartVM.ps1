#requires -Version 5.1
param([Parameter(Mandatory=$true)][string]$Config)
$ErrorActionPreference = 'Stop'
try {
    $c = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
    $id = [Guid]::Parse([string]$c.vm_id)
    if ($id -eq [Guid]::Empty) { throw 'invalid' }
    $vm = Get-VM -Id $id
    if ($vm.State -eq 'Off') { Start-VM -VM $vm | Out-Null }
    elseif ($vm.State -notin @('Running','Starting')) { throw 'state' }
    $deadline = (Get-Date).AddSeconds(180)
    do {
        $vm = Get-VM -Id $id
        if ($vm.State -eq 'Running') { exit 0 }
        Start-Sleep -Seconds 5
    } while ((Get-Date) -lt $deadline)
} catch { }
exit 1
