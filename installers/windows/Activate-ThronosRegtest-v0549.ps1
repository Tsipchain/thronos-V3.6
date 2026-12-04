param(
  [Parameter(Mandatory = $true)][string]$MigrationCertificate,
  [Parameter(Mandatory = $true)][string]$MigrationAttestation,
  [Parameter(Mandatory = $true)][string]$AuthorityConfigFile,
  [string]$InstallRoot = "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement"
)
$ErrorActionPreference = 'Stop'

$packageStage = Join-Path $InstallRoot 'package-v0.5.4.9'
$venvPython = Join-Path $InstallRoot '.venv\Scripts\python.exe'
$authorityConfig = Get-Content -Raw $AuthorityConfigFile | ConvertFrom-Json
if (-not $authorityConfig.witness_database) { throw 'Windows authority config must name the existing independent witness_database.' }
if (-not (Test-Path $packageStage) -or -not (Test-Path $venvPython)) { throw 'v0.5.4.9 has not been staged with the existing runtime.' }
$env:PYTHONPATH = $packageStage
$oldRegistry = Join-Path $packageStage 'config\regtest-v0547\trusted-regtest-registry.json'
$oldPin = Join-Path $packageStage 'config\regtest-v0547\trusted-regtest-registry.pin.json'
$newRegistry = Join-Path $packageStage 'config\regtest-v0549\trusted-regtest-registry.json'
$newPin = Join-Path $packageStage 'config\regtest-v0549\trusted-regtest-registry.pin.json'
& $venvPython -m thronos_regtest_settlement.cli verify-rotation-migration `
  --old-registry $oldRegistry --old-pin $oldPin --new-registry $newRegistry --new-pin $newPin `
  --certificate $MigrationCertificate --attestation $MigrationAttestation `
  --witness-database $authorityConfig.witness_database
if ($LASTEXITCODE -ne 0) { throw 'Migration proof and independent epoch-2 witness did not verify; active launcher remains unchanged.' }

$launcher = Join-Path $InstallRoot 'thronos-regtest.cmd'
$backup = Join-Path $InstallRoot 'thronos-regtest.v0548.cmd'
if (-not (Test-Path $launcher)) { throw 'Existing v0.5.4.8 launcher was not found.' }
if (Test-Path $backup) { throw 'A v0.5.4.8 launcher backup already exists; inspect before activation.' }
Copy-Item $launcher $backup
$temp = $launcher + '.v0549-new'
@"
@echo off
set "PYTHONPATH=$packageStage"
"$venvPython" -m thronos_regtest_settlement.cli %*
"@ | Set-Content -Encoding Ascii $temp
Move-Item -Force $temp $launcher
Write-Host 'v0.5.4.9 launcher activated after independent epoch-2 verification.'
Write-Host "Previous launcher preserved at: $backup"
Write-Host 'No Bitcoin Core wallet, PSBT, journal, reserve or financial flag was changed by activation.'
