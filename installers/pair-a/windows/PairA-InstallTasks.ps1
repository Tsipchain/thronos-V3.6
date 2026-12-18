#requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$ReleaseRoot,
    [Parameter(Mandatory=$true)][string]$RuntimeRoot,
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$ConfigRoot,
    [Parameter(Mandatory=$true)][string]$ServiceAccount,
    [Parameter(Mandatory=$true)][string]$VmAccount,
    [switch]$Apply
)
$ErrorActionPreference = 'Stop'
if (-not $Apply) { throw 'Explicit -Apply required after ACL and account review.' }
. (Join-Path $PSScriptRoot 'PairA-CheckAcl.ps1')
foreach ($name in @('THRONOS-PairA-VM','THRONOS-PairA-Witness')) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw 'Existing task: export and remove it after quiescing.' }
}
foreach ($p in @($ReleaseRoot,$RuntimeRoot,$Python,$ConfigRoot)) {
    if (-not [IO.Path]::IsPathRooted($p) -or -not (Test-Path -LiteralPath $p)) { throw 'Absolute existing paths required.' }
    if ($p.Contains('"') -or $p.Contains([char]10) -or $p.Contains([char]13)) { throw 'Invalid path.' }
}
Assert-PairProtectedPath $ReleaseRoot -Recurse
Assert-PairParents $ReleaseRoot
Assert-PairParents $RuntimeRoot
Assert-PairProtectedPath $RuntimeRoot
Assert-PairProtectedPath (Join-Path $RuntimeRoot 'thronos_regtest_settlement') -Recurse
Assert-PairProtectedPath (Join-Path $RuntimeRoot 'services') -Recurse
Assert-PairProtectedPath (Split-Path -Parent $Python) -Recurse
Assert-PairParents $Python
$venvRoot = Split-Path -Parent (Split-Path -Parent $Python)
$venvConfig = Join-Path $venvRoot 'pyvenv.cfg'
if (Test-Path -LiteralPath $venvConfig) {
    Assert-PairProtectedPath $venvRoot -Recurse
    $homeLine = Get-Content -LiteralPath $venvConfig | Where-Object { $_ -match '^home\s*=' } | Select-Object -First 1
    if (-not $homeLine) { throw 'Virtual environment base interpreter missing.' }
    # Parse the first equals sign without shell evaluation.
    $basePython = $homeLine.Substring($homeLine.IndexOf('=') + 1).Trim()
    Assert-PairParents $basePython
    Assert-PairProtectedPath $basePython -Recurse
}
Assert-PairProtectedPath $ConfigRoot -Recurse
Assert-PairParents $ConfigRoot
$run = Join-Path $ReleaseRoot 'run.py'
$vm = Join-Path $ReleaseRoot 'installers\pair-a\windows\PairA-StartVM.ps1'
$signer = Join-Path $ConfigRoot 'signer.json'
$witness = Join-Path $ConfigRoot 'witness.json'
$vmConfig = Join-Path $ConfigRoot 'vm.json'
foreach ($p in @($run,$vm,$signer,$witness,$vmConfig)) {
    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { throw 'Required file missing.' }
}
function Register-PairTask($Name,$Exe,$Arguments,$Account) {
    $action = New-ScheduledTaskAction -Execute $Exe -Argument $Arguments
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
    $principal = New-ScheduledTaskPrincipal -UserId $Account -LogonType S4U -RunLevel Limited
    Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Settings $settings -Principal $principal | Out-Null
}
# The VM account needs Hyper-V rights; the service account must not have them.
# S4U cannot access network resources requiring Windows credentials. mTLS uses
# separately ACL-protected certificates. Verify account rights before applying.
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$created = @()
try {
    Register-PairTask 'THRONOS-PairA-VM' $ps ('-NoProfile -NonInteractive -File "{0}" -Config "{1}"' -f $vm,$vmConfig) $VmAccount
    $created += 'THRONOS-PairA-VM'
    $base = '-I -B "{0}" --runtime-root "{1}"' -f $run,$RuntimeRoot
    Register-PairTask 'THRONOS-PairA-Witness' $Python ($base + (' witness --config "{0}" --role witness' -f $witness)) $ServiceAccount
    $created += 'THRONOS-PairA-Witness'
} catch {
    foreach ($name in $created) { Unregister-ScheduledTask -TaskName $name -Confirm:$false }
    throw
}
# Signer monitor belongs on Debian, not on Windows.
