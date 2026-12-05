param(
  [Parameter(Mandatory = $true)][string]$BundleRoot,
  [string]$InstallRoot = "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement"
)
$ErrorActionPreference = 'Stop'
$venvPython = Join-Path $InstallRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPython)) { throw 'Existing v0.5.4.8 runtime was not found. Run the original installer once before this side-by-side upgrade.' }
# Use a character code: this expression works in Windows PowerShell 5.1 and PowerShell 7.
& $venvPython -c 'import cryptography; assert tuple(map(int, cryptography.__version__.split(chr(46))[:2])) >= (41, 0)'
if ($LASTEXITCODE -ne 0) { throw 'Existing runtime dependencies are not compatible; the upgrade will not reinstall or change them.' }

$resolvedBundle = (Resolve-Path $BundleRoot).Path
$manifest = Join-Path $resolvedBundle 'bundle-manifest.sha256'
if (-not (Test-Path $manifest)) { throw 'Bundle SHA256 manifest is missing.' }
foreach ($line in Get-Content $manifest) {
  if ($line -notmatch '^([0-9a-f]{64})\s+(.+)$') { throw 'Bundle manifest contains a malformed row.' }
  $relative = $Matches[2].Replace('/', '\')
  if ([IO.Path]::IsPathRooted($relative) -or $relative.Split('\') -contains '..') { throw 'Bundle manifest path escapes its root.' }
  $path = Join-Path $resolvedBundle $relative
  if (-not (Test-Path $path -PathType Leaf)) { throw "Bundle file is missing: $relative" }
  if ((Get-FileHash -Algorithm SHA256 $path).Hash.ToLowerInvariant() -ne $Matches[1]) { throw "Bundle digest mismatch: $relative" }
}

$packageStage = Join-Path $InstallRoot 'package-v0.5.5.0'
if (Test-Path $packageStage) { throw 'v0.5.5.0 staging directory already exists; preserve it and inspect before retrying.' }
New-Item -ItemType Directory -Path $packageStage | Out-Null
try {
  Copy-Item -Recurse (Join-Path $resolvedBundle 'thronos_regtest_settlement') $packageStage
  Copy-Item -Recurse (Join-Path $resolvedBundle 'config') $packageStage
  Copy-Item -Recurse (Join-Path $resolvedBundle 'docs') $packageStage
  $env:PYTHONPATH = $packageStage
  $registry = Join-Path $packageStage 'config\regtest-v0550\trusted-regtest-registry.json'
  $pin = Join-Path $packageStage 'config\regtest-v0550\trusted-regtest-registry.pin.json'
  & $venvPython -m thronos_regtest_settlement.cli registry-verify --registry $registry --pin $pin
  if ($LASTEXITCODE -ne 0) { throw 'New v0.5.5.0 public registry verification failed.' }
  $commandPath = Join-Path $InstallRoot 'thronos-regtest-v0550.cmd'
  @"
@echo off
set "PYTHONPATH=$packageStage"
"$venvPython" -m thronos_regtest_settlement.cli %*
"@ | Set-Content -Encoding Ascii $commandPath
  Write-Host "Staged v0.5.5.0 beside the existing runtime: $packageStage"
  Write-Host "Candidate command: $commandPath"
  Write-Host 'This is a side-by-side staging operation. It does not activate recovery, change the existing launcher, or mutate signer state.'
  Write-Host 'Run recovery-inspect before any bootstrap/migration. Initialized state requires the independent recovery anchor.'
} catch { throw }
