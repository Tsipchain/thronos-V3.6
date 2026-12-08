param(
  [Parameter(Mandatory = $true)][string]$BundleRoot,
  [string]$InstallRoot = "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement"
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$AllowedManifest = @(
  'README.md',
  'Apply-ThronosRegtest-BroadcastLifecycle-P1R3.ps1',
  'Rollback-ThronosRegtest-BroadcastLifecycle-P1R3.ps1',
  'thronos_regtest_settlement/cli.py',
  'thronos_regtest_settlement/witness.py',
  'thronos_regtest_settlement/workflow.py'
)
$AllowedModules = @(
  'thronos_regtest_settlement/cli.py',
  'thronos_regtest_settlement/witness.py',
  'thronos_regtest_settlement/workflow.py'
)

function Get-Sha256([string]$Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-ComparableAclSddl([string]$Path) {
  return ((Get-Acl -LiteralPath $Path).Sddl).Replace('D:AI', 'D:')
}

function Replace-Atomically([string]$Source, [string]$Target) {
  $parent = Split-Path -Parent $Target
  $swapBackup = [IO.Path]::Combine([string]$parent, ('.p1r3-swap-' + [Guid]::NewGuid().ToString('N')))
  $completed = $false
  try {
    [IO.File]::Replace($Source, $Target, $swapBackup, $true)
    $completed = $true
  } finally {
    if ($completed -and (Test-Path -LiteralPath $swapBackup)) { Remove-Item -LiteralPath $swapBackup -Force }
  }
}

function Assert-NoReparse([string]$Path) {
  $full = [IO.Path]::GetFullPath($Path)
  $root = [IO.Path]::GetPathRoot($full)
  $current = $root
  $tail = $full.Substring($root.Length)
  foreach ($part in ($tail -split '[\\/]')) {
    if ([string]::IsNullOrEmpty($part)) { continue }
    $current = [IO.Path]::Combine([string]$current, [string]$part)
    if (Test-Path -LiteralPath $current) {
      $item = Get-Item -LiteralPath $current -Force
      if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "Refusing a reparse point in the install or package path: $current"
      }
    }
  }
}

function Restore-One([string]$Target, [string]$Backup, $Record) {
  $temp = [IO.Path]::Combine((Split-Path -Parent ([string]$Target)), ('.p1r3-restore-' + [Guid]::NewGuid().ToString('N')))
  try {
    [IO.File]::Copy($Backup, $temp, $false)
    $acl = New-Object System.Security.AccessControl.FileSecurity
    $acl.SetSecurityDescriptorSddlForm([string]$Record.AclSddl)
    Set-Acl -LiteralPath $temp -AclObject $acl
    Replace-Atomically $temp $Target
    Set-Acl -LiteralPath $Target -AclObject $acl
    [IO.File]::SetAttributes($Target, [IO.FileAttributes][int]$Record.Attributes)
    if ((Get-Sha256 $Target) -ne [string]$Record.OriginalSha256) {
      throw "Restored file hash mismatch: $Target"
    }
    $actualSddl = Get-ComparableAclSddl $Target
    $expectedSddl = ([string]$Record.AclSddl).Replace('D:AI', 'D:')
    if ($actualSddl -ne $expectedSddl) { throw "Restored ACL mismatch: $Target" }
  } finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
  }
}

$bundle = (Resolve-Path -LiteralPath $BundleRoot).Path
$install = [IO.Path]::GetFullPath($InstallRoot)
$packageRoot = [IO.Path]::Combine([string]$install, 'package-v0.5.5.0')
$moduleRoot = [IO.Path]::Combine([string]$packageRoot, 'thronos_regtest_settlement')
$python = [IO.Path]::Combine([string]$install, '.venv\Scripts\python.exe')
$backupRoot = [IO.Path]::Combine([string]$install, 'p1-r3-rollback')
$manifest = [IO.Path]::Combine([string]$bundle, 'SHA256SUMS')

Write-Host 'P1-R3 phase: validating package and installation paths.'
Assert-NoReparse $bundle
Assert-NoReparse $install
if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { throw 'Package SHA256SUMS is missing.' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Existing v0.5.5.0 virtual environment is missing.' }
if (-not (Test-Path -LiteralPath $moduleRoot -PathType Container)) { throw 'Existing v0.5.5.0 module directory is missing.' }
if (Test-Path -LiteralPath $backupRoot) { throw "Rollback directory already exists; preserve and inspect it: $backupRoot" }

$entries = @{}
foreach ($line in Get-Content -LiteralPath $manifest) {
  if ($line -notmatch '^([0-9a-f]{64})  ([A-Za-z0-9_./-]+)$') { throw 'Malformed SHA256SUMS row.' }
  $relative = $Matches[2]
  $isAllowed = $false
  foreach ($candidate in $AllowedManifest) {
    if ([string]::Equals($candidate, $relative, [StringComparison]::Ordinal)) { $isAllowed = $true; break }
  }
  if (-not $isAllowed -or $entries.ContainsKey($relative)) { throw "Unexpected or duplicate package file: $relative" }
  $relativePath = [string]$relative
  Write-Host "P1-R3 phase: validating manifest entry $relativePath"
  $source = [IO.Path]::Combine([string]$bundle, [string]$relativePath.Replace('/', '\'))
  Assert-NoReparse $source
  if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Package source is missing: $relative" }
  if ((Get-Sha256 $source) -ne $Matches[1]) { throw "Package source checksum mismatch: $relative" }
  $entries[$relative] = $source
}
if ($entries.Count -ne $AllowedManifest.Count) { throw 'Package manifest does not contain the exact approved payload set.' }
foreach ($relative in $AllowedModules) {
  if (-not $entries.ContainsKey($relative)) { throw "Package module is missing from SHA256SUMS: $relative" }
}

$records = @()
foreach ($relative in $AllowedModules) {
  $relativePath = [string]$relative
  $target = [IO.Path]::Combine([string]$packageRoot, [string]$relativePath.Replace('/', '\'))
  Assert-NoReparse $target
  if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { throw "Installed module is missing: $relative" }
  $item = Get-Item -LiteralPath $target -Force
  $records += [pscustomobject]@{
    Path = $relative
    OriginalSha256 = (Get-Sha256 $target)
    UpdatedSha256 = (Get-Sha256 $entries[$relative])
    AclSddl = (Get-Acl -LiteralPath $target).Sddl
    Attributes = [int]$item.Attributes
  }
}

New-Item -ItemType Directory -Path $backupRoot | Out-Null
try {
  foreach ($record in $records) {
    $recordPath = [string]$record.Path
    $backup = [IO.Path]::Combine([string]$backupRoot, [string]($recordPath.Replace('/', '\') + '.before'))
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backup) | Out-Null
    $recordPath = [string]$record.Path
    $target = [IO.Path]::Combine([string]$packageRoot, [string]$recordPath.Replace('/', '\'))
    [IO.File]::Copy($target, $backup, $false)
    if ((Get-Sha256 $backup) -ne $record.OriginalSha256) { throw "Backup checksum mismatch: $($record.Path)" }
  }
  $rollbackDocument = [pscustomobject]@{ schema = 'thronos-regtest-p1-r3-rollback-v1'; files = @($records) }
  ConvertTo-Json -InputObject $rollbackDocument -Depth 5 | Set-Content -LiteralPath ([IO.Path]::Combine([string]$backupRoot, 'rollback.json')) -Encoding UTF8

  foreach ($record in $records) {
    $recordPath = [string]$record.Path
    $target = [IO.Path]::Combine([string]$packageRoot, [string]$recordPath.Replace('/', '\'))
    $temp = [IO.Path]::Combine((Split-Path -Parent ([string]$target)), ('.p1r3-stage-' + [Guid]::NewGuid().ToString('N')))
    try {
      [IO.File]::Copy($entries[$record.Path], $temp, $false)
      $acl = New-Object System.Security.AccessControl.FileSecurity
      $acl.SetSecurityDescriptorSddlForm([string]$record.AclSddl)
      Set-Acl -LiteralPath $temp -AclObject $acl
      [IO.File]::SetLastWriteTimeUtc($temp, [DateTime]::UtcNow.AddSeconds(3))
      Replace-Atomically $temp $target
      Set-Acl -LiteralPath $target -AclObject $acl
      [IO.File]::SetAttributes($target, [IO.FileAttributes][int]$record.Attributes)
      if ((Get-Sha256 $target) -ne $record.UpdatedSha256) { throw "Updated module checksum mismatch: $($record.Path)" }
      $actualAclSddl = Get-ComparableAclSddl $target
      $expectedAclSddl = ([string]$record.AclSddl).Replace('D:AI', 'D:')
      if ($actualAclSddl -ne $expectedAclSddl) {
        throw "Module ACL changed during replacement: $($record.Path); expected=[$($record.AclSddl)]; actual=[$actualAclSddl]"
      }
    } finally {
      if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
    }
  }

  $oldPythonPath = $env:PYTHONPATH
  try {
    $env:PYTHONPATH = $packageRoot
    & $python -c 'from thronos_regtest_settlement import cli, witness, workflow; assert callable(witness.read_checkpoint_readonly); assert callable(workflow.broadcast_transaction); assert callable(cli.command_broadcast)'
    if ($LASTEXITCODE -ne 0) { throw 'Updated settlement modules failed the existing-venv import smoke test.' }
  } finally { $env:PYTHONPATH = $oldPythonPath }
  Write-Host "P1-R3 modules atomically updated under $moduleRoot"
  Write-Host "Rollback data and SHA256-checked originals: $backupRoot"
  Write-Host 'The update did not access the witness database or transaction artifacts.'
} catch {
  $rollback = [IO.Path]::Combine([string]$backupRoot, 'rollback.json')
  if (Test-Path -LiteralPath $rollback) {
    $document = Get-Content -LiteralPath $rollback -Raw | ConvertFrom-Json
    if ($document.schema -ne 'thronos-regtest-p1-r3-rollback-v1') { throw 'Rollback manifest schema is invalid; preserve the saved rollback directory.' }
    $saved = @($document.files)
    [array]::Reverse($saved)
    foreach ($record in $saved) {
      $recordPath = [string]$record.Path
      $target = [IO.Path]::Combine([string]$packageRoot, [string]$recordPath.Replace('/', '\'))
      $backup = [IO.Path]::Combine([string]$backupRoot, [string]($recordPath.Replace('/', '\') + '.before'))
      if ((Test-Path -LiteralPath $target) -and (Test-Path -LiteralPath $backup) -and (Get-Sha256 $backup) -eq $record.OriginalSha256) {
        if ((Get-Sha256 $target) -eq $record.UpdatedSha256) { Restore-One $target $backup $record }
      }
    }
  }
  throw
}
