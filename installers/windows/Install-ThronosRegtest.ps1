param(
  [string]$BundleRoot = (Split-Path -Parent $MyInvocation.MyCommand.Path),
  [string]$InstallRoot = "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement"
)
$ErrorActionPreference = 'Stop'

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
  throw 'Python Launcher is required. Install Python 3.12 x64, then rerun this installer.'
}
& py -3.12 -c 'import sys; assert sys.version_info[:2] == (3,12)'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 is required.' }

$PackageRoot = Join-Path $InstallRoot 'package'
$VenvRoot = Join-Path $InstallRoot '.venv'
New-Item -ItemType Directory -Force -Path $PackageRoot | Out-Null
Copy-Item -Recurse -Force (Join-Path $BundleRoot 'thronos_regtest_settlement') $PackageRoot
Copy-Item -Recurse -Force (Join-Path $BundleRoot 'config') $PackageRoot
Copy-Item -Recurse -Force (Join-Path $BundleRoot 'docs') $PackageRoot
Copy-Item -Recurse -Force (Join-Path $BundleRoot 'wheelhouse') $InstallRoot
Copy-Item -Force (Join-Path $BundleRoot 'requirements-regtest-runtime.txt') $InstallRoot

if (-not (Test-Path $VenvRoot)) { & py -3.12 -m venv $VenvRoot }
$Python = Join-Path $VenvRoot 'Scripts\python.exe'
& $Python -m pip install --no-index --find-links (Join-Path $InstallRoot 'wheelhouse') -r (Join-Path $InstallRoot 'requirements-regtest-runtime.txt')
if ($LASTEXITCODE -ne 0) { throw 'Offline dependency install failed.' }

$Registry = Join-Path $PackageRoot 'config\regtest-v0547\trusted-regtest-registry.json'
$Pin = Join-Path $PackageRoot 'config\regtest-v0547\trusted-regtest-registry.pin.json'
$env:PYTHONPATH = $PackageRoot
& $Python -m thronos_regtest_settlement.cli registry-verify --registry $Registry --pin $Pin
if ($LASTEXITCODE -ne 0) { throw 'Pinned public registry verification failed.' }

$CommandFile = Join-Path $InstallRoot 'thronos-regtest.cmd'
@"
@echo off
set "PYTHONPATH=$PackageRoot"
"$Python" -m thronos_regtest_settlement.cli %*
"@ | Set-Content -Encoding Ascii $CommandFile
Write-Host "Installed local Regtest package: $InstallRoot"
Write-Host "Command: $CommandFile"
Write-Host 'No Bitcoin Core settings or financial flags were changed. Private keys remain in their existing encrypted local stores.'
