#requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Bitcoind,
    [Parameter(Mandatory=$true)][string]$CoreSha256,
    [Parameter(Mandatory=$true)][string]$Mapping,
    [Parameter(Mandatory=$true)][string]$Kit,
    [Parameter(Mandatory=$true)][string]$Evidence
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'PairA-CheckAcl.ps1')
. (Join-Path $PSScriptRoot 'PairA-CheckPython.ps1')
try {
    Assert-PairPython $Python
    Assert-PairParents $Bitcoind
    Assert-PairProtectedPath $Bitcoind
    $root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
    Assert-PairParents $root
    Assert-PairProtectedPath $root -Recurse
    if ((Get-FileHash -LiteralPath $Bitcoind -Algorithm SHA256).Hash -ne $CoreSha256) { throw 'Core digest mismatch.' }
    Assert-PairParents (Split-Path -Parent $Kit)
    Assert-PairParents (Split-Path -Parent $Evidence)
    $privateDir = Get-Item -LiteralPath (Split-Path -Parent $Kit)
    $allowed = @('S-1-5-18','S-1-5-32-544',[Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
    foreach ($ace in (Get-Acl -LiteralPath $privateDir.FullName).GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
        if ($ace.AccessControlType -eq 'Allow' -and $allowed -notcontains $ace.IdentityReference.Value) { throw 'Private session directory required.' }
    }
    if ((Test-Path -LiteralPath $Kit) -or (Test-Path -LiteralPath $Evidence)) { throw 'Fresh output paths required.' }
    $link = Get-Content -LiteralPath $Mapping -Raw | ConvertFrom-Json
    $ip = Get-NetIPAddress -IPAddress $link.server_ip
    $adapter = Get-VMNetworkAdapter -ManagementOS | Where-Object { $_.MacAddress -eq ((Get-NetAdapter -InterfaceIndex $ip.InterfaceIndex).MacAddress -replace '-') }
    if (@($adapter).Count -ne 1 -or (Get-VMSwitch -Name $adapter.SwitchName).SwitchType -ne 'Internal') { throw 'Isolated internal switch required.' }
    $busy = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @(9444,9445,9446,9447,19444) }
    if ($busy) { throw 'Acceptance ports already in use.' }
    if ((Read-Host 'Type START DISPOSABLE REGTEST to proceed') -cne 'START DISPOSABLE REGTEST') { throw 'Cancelled.' }
    & $Python -I -B (Join-Path $root 'run_ops1b.py') accept-host --bitcoind $Bitcoind --mapping $Mapping --kit $Kit --evidence $Evidence
    if ($LASTEXITCODE -ne 0) { throw 'Acceptance stopped.' }
} catch {
    Write-Error 'Disposable acceptance blocked. Inspect local prerequisites; no live state is used.'
    exit 1
}
