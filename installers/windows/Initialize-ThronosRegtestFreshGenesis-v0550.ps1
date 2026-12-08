param(
  [Parameter(Mandatory = $true)][string]$Cli,
  [Parameter(Mandatory = $true)][string]$Config,
  [Parameter(Mandatory = $true)][string]$DebianPreflight,
  [Parameter(Mandatory = $true)][string]$AuthorizationOut
)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
  throw 'Run this bootstrap wrapper with Windows PowerShell 5.1.'
}
$env:EARN_BTC_EXTERNAL_CASHOUT_ENABLED = '0'
$env:EARN_BTC_AUTOMATIC_PAYOUT_ENABLED = '0'
$env:BTC_DEPOSIT_DELIVERY_ENABLED = '0'
$env:CREDIT_ENABLED = '0'
foreach ($file in @($Cli, $Config, $DebianPreflight)) {
  if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Required input is missing: $file" }
}
$preflight = Get-Content -LiteralPath $DebianPreflight -Raw | ConvertFrom-Json
if ($preflight.state -ne 'verified_never_initialized' -or $preflight.candidate_for_fresh_genesis -ne $true -or
    $preflight.open_reservations -ne 0 -or $preflight.witness_state -ne 'uninitialized') {
  throw 'Debian preflight is not a verified never-initialized result. Stop and investigate.'
}
$stopped = Read-Host 'Stop the Windows witness service, then type WITNESS SERVICE STOPPED'
if ($stopped -cne 'WITNESS SERVICE STOPPED') { throw 'Witness service stop was not confirmed.' }
& $Cli fresh-bootstrap-approve --config $Config --debian-preflight $DebianPreflight --output $AuthorizationOut
if ($LASTEXITCODE -ne 0) { throw 'Dual-signed fresh-genesis approval failed.' }
& $Cli fresh-bootstrap-witness --config $Config --authorization $AuthorizationOut
if ($LASTEXITCODE -ne 0) { throw 'Witness rejected fresh-genesis approval; preserve all state for review.' }
Write-Host 'Fresh v0550 genesis is committed on the witness. Restart the Windows witness service, then run the Debian journal step.'
Write-Host 'No Bitcoin signing, broadcast, reserve movement, or production flag activation occurred.'
