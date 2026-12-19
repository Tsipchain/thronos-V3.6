#requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Config,
    [switch]$Apply
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'PairA-CheckAcl.ps1')
. (Join-Path $PSScriptRoot 'PairA-CheckPython.ps1')
function Get-TextHash([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}
function Get-DefinitionAcl([string]$Type, [string]$Name) {
    if ($Type -eq 'service') {
        $raw = & "$env:SystemRoot\System32\sc.exe" sdshow $Name
        if ($LASTEXITCODE -ne 0) { throw 'Service ACL unavailable.' }
        $sddl = ($raw | Where-Object { $_ -match '^[OGDS]:' } | Select-Object -First 1).Trim()
    } else {
        $scheduler = New-Object -ComObject 'Schedule.Service'
        $scheduler.Connect()
        $sddl = $scheduler.GetFolder('\').GetTask($Name).GetSecurityDescriptor(7)
    }
    if (!$sddl) { throw 'ACL unavailable.' }
    return (Get-TextHash $sddl)
}
function Invoke-Check([string]$Operation) {
    $out = & $Python -I -B (Join-Path $PSScriptRoot '..\..\..\run_ops1b.py') $Operation --config $Config
    if ($LASTEXITCODE -ne 0) { throw 'Read-only validation failed.' }
    return ($out | ConvertFrom-Json)
}
function Wait-Ready([scriptblock]$Check) {
    $deadline = (Get-Date).AddSeconds(180)
    do {
        try { if (& $Check) { return } } catch { }
        Start-Sleep -Seconds 3
    } while ((Get-Date) -lt $deadline)
    throw 'Dependency readiness timed out.'
}
try {
    Assert-PairPython $Python
    Assert-PairParents $Config
    Assert-PairProtectedPath $Config
    Assert-PairParents $PSScriptRoot
    Assert-PairProtectedPath (Join-Path $PSScriptRoot '..\..\..') -Recurse
    $mapping = Invoke-Check 'enrollment'
    $core = $mapping.roles.windows_core
    if ((Get-DefinitionAcl 'service' $core.name) -ne $core.acl_sha256 -or
        (Get-DefinitionAcl 'task' $mapping.roles.windows_witness.name) -ne $mapping.roles.windows_witness.acl_sha256) {
        throw 'Service or task ACL mismatch.'
    }
    Assert-PairParents $core.config_file
    Assert-PairProtectedPath $core.config_file
    $svc = Get-CimInstance Win32_Service -Filter ("Name='" + $core.name + "'")
    if (!$svc -or $svc.StartName -ne $core.user -or (Get-TextHash $svc.PathName) -ne $core.definition_sha256) { throw 'Core service identity mismatch.' }
    $line = [string]$svc.PathName
    if ($line -match '^"([^"]+)"\s*(.*)$') { $exe = $Matches[1]; $argsText = $Matches[2] }
    elseif ($line -match '^([^ ]+)\s+(.*)$') { $exe = $Matches[1]; $argsText = $Matches[2] }
    else { throw 'Core command invalid.' }
    Assert-PairParents $exe
    Assert-PairProtectedPath $exe
    if ([IO.Path]::GetFileName($exe) -ne 'bitcoind.exe' -or
        (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant() -ne $core.binary_sha256) { throw 'Core binary mismatch.' }
    $chainSelectors = [regex]::Matches($argsText, '(?i)(?:^|\s)"?-(?:regtest|noregtest|chain|nochain|testnet|signet)[^\s"]*')
    $dataSelectors = [regex]::Matches($argsText, '(?i)(?:^|\s)"?-(?:datadir|nodatadir)=')
    if ($chainSelectors.Count -ne 1 -or $dataSelectors.Count -ne 1 -or
        $chainSelectors[0].Value.Trim().Trim('"') -notmatch '^(-regtest(=1)?|-chain=regtest)$' -or
        $argsText -match '(?i)(^|\s)"?-(testnet|signet|noregtest|includeconf|noconf|rpcwhitelist|norpc|rpcauth|rpcuser|rpcpassword)') {
        throw 'Core chain invalid.'
    }
    # Match complete arguments, including quoted paths.
    $escapedData = [regex]::Escape([string]$core.data_dir)
    $escapedConf = [regex]::Escape([string]$core.config_file)
    if ($argsText -notmatch ('(^|\s)"?-datadir=' + $escapedData + '"?(\s|$)') -or
        $argsText -notmatch ('(^|\s)"?-conf=' + $escapedConf + '"?(\s|$)')) { throw 'Core paths mismatch.' }
    $null = Invoke-Check 'local-core' 
    if (!$Apply) { Write-Output 'Preflight passed. Use -Apply to start enrolled services.'; exit 0 }
    if ($svc.State -eq 'Stopped') { Start-Service -Name $core.name }
    elseif ($svc.State -ne 'Running') { throw 'Core service not safe to start.' }
    Wait-Ready { (Get-Service -Name $core.name).Status -eq 'Running' }
    $running = Get-CimInstance Win32_Process -Filter ("ProcessId=" + (Get-CimInstance Win32_Service -Filter ("Name='" + $core.name + "'")).ProcessId)
    if (!$running -or $running.ExecutablePath -ne $exe -or $running.CommandLine -ne $line) { throw 'Running Core identity mismatch.' }
    $vm = Get-VM -Id ([Guid]$mapping.vm_id)
    if ($vm.AutomaticStartAction -ne 'Nothing') { throw 'Disable automatic VM restore before enrollment.' }
    if ($vm.State -eq 'Off') { Start-VM -VM $vm | Out-Null }
    elseif ($vm.State -ne 'Running') { throw 'Saved, paused or transitional VM requires manual review.' }
    Wait-Ready { (Get-VM -Id ([Guid]$mapping.vm_id)).State -eq 'Running' }
    # This proves Debian Core and peer readiness over the pinned mTLS link.
    $null = Invoke-Check 'wait-peer'
    $task = $mapping.roles.windows_witness
    $xml = Export-ScheduledTask -TaskName $task.name
    $registered = Get-ScheduledTask -TaskName $task.name
    if ((Get-TextHash $xml) -ne $task.definition_sha256 -or $registered.Principal.UserId -ne $task.user -or
        @($registered.Triggers | Where-Object { $_ }).Count -ne 0 -or @($registered.Actions).Count -ne 1) { throw 'Witness task identity mismatch.' }
    $action = $registered.Actions[0]
    if ($action.Arguments -notmatch '(^|\s)--service\s+witness(\s|$)' -or
        $action.Arguments -notmatch '(^|\s)--role\s+witness(\s|$)' -or
        $action.Arguments -notmatch 'run_ops1b\.py' -or
        $action.Arguments -notmatch '(^|\s)-I\s+-B(\s|$)' -or
        $action.Arguments -match '(?i)(broadcast|unlock)') { throw 'Witness action invalid.' }
    Assert-PairParents $action.Execute
    Assert-PairProtectedPath $action.Execute
    if ($registered.State -ne 'Running') {
        if ($registered.State -ne 'Ready') { throw 'Witness task not ready.' }
        Start-ScheduledTask -TaskName $task.name
    }
    Wait-Ready { (Get-ScheduledTask -TaskName $task.name).State -eq 'Running' }
    Wait-Ready {
        $null = & $Python -I -B (Join-Path $PSScriptRoot '..\..\..\run_ops1b.py') status --config $Config --role witness
        $LASTEXITCODE -eq 0
    }
    Write-Output 'Enrolled dependencies and witness verified.' 
} catch {
    Write-Error 'OPS1B_BOOT_BLOCKED: inspect protected enrollment and local service state.'
    exit 1
}
