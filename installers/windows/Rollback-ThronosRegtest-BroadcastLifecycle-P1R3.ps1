param([string]$InstallRoot = "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement")
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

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
        throw "Refusing a reparse point in the install path: $current"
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
    [IO.File]::SetAttributes($temp, [IO.FileAttributes][int]$Record.Attributes)
    Replace-Atomically $temp $Target
    Set-Acl -LiteralPath $Target -AclObject $acl
    if ((Get-Sha256 $Target) -ne [string]$Record.OriginalSha256) { throw "Restored file hash mismatch: $Target" }
    $actualSddl = Get-ComparableAclSddl $Target
    $expectedSddl = ([string]$Record.AclSddl).Replace('D:AI', 'D:')
    if ($actualSddl -ne $expectedSddl) { throw "Restored ACL mismatch: $Target" }
  } finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
  }
}

$install = [IO.Path]::GetFullPath($InstallRoot)
$packageRoot = [IO.Path]::Combine([string]$install, 'package-v0.5.5.0')
$backupRoot = [IO.Path]::Combine([string]$install, 'p1-r3-rollback')
$manifest = [IO.Path]::Combine([string]$backupRoot, 'rollback.json')
Assert-NoReparse $install
if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) { throw "SHA-verified P1-R3 rollback record is missing: $manifest" }
$document = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
if ($document.schema -ne 'thronos-regtest-p1-r3-rollback-v1') { throw 'Rollback manifest schema is invalid.' }
$records = @($document.files)
$allowed = @('thronos_regtest_settlement/cli.py','thronos_regtest_settlement/witness.py','thronos_regtest_settlement/workflow.py')
if ($records.Count -ne $allowed.Count) { throw 'Rollback record does not contain the exact three-module update set.' }

foreach ($record in $records) {
  if ($allowed -notcontains [string]$record.Path) { throw "Unexpected rollback path: $($record.Path)" }
  $recordPath = [string]$record.Path
  $target = [IO.Path]::Combine([string]$packageRoot, [string]$recordPath.Replace('/', '\'))
  $backup = [IO.Path]::Combine([string]$backupRoot, [string]($recordPath.Replace('/', '\') + '.before'))
  Assert-NoReparse $target
  Assert-NoReparse $backup
  if (-not (Test-Path -LiteralPath $target -PathType Leaf) -or -not (Test-Path -LiteralPath $backup -PathType Leaf)) {
    throw "Rollback target or backup is missing: $($record.Path)"
  }
  if ((Get-Sha256 $backup) -ne [string]$record.OriginalSha256) { throw "Rollback backup SHA256 mismatch: $($record.Path)" }
  $targetHash = Get-Sha256 $target
  if ($targetHash -ne [string]$record.UpdatedSha256 -and $targetHash -ne [string]$record.OriginalSha256) {
    throw "Installed file has changed since P1-R3; refusing to overwrite: $($record.Path)"
  }
}

$ordered = @($records)
[array]::Reverse($ordered)
foreach ($record in $ordered) {
  $recordPath = [string]$record.Path
  $target = [IO.Path]::Combine([string]$packageRoot, [string]$recordPath.Replace('/', '\'))
  $backup = [IO.Path]::Combine([string]$backupRoot, [string]($recordPath.Replace('/', '\') + '.before'))
  if ((Get-Sha256 $target) -eq [string]$record.OriginalSha256) { continue }
  Restore-One $target $backup $record
}

$python = [IO.Path]::Combine([string]$install, '.venv\Scripts\python.exe')
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Existing v0.5.5.0 virtual environment is missing; module files were restored but smoke test could not run.' }
$oldPythonPath = $env:PYTHONPATH
try {
  $env:PYTHONPATH = $packageRoot
  & $python -c 'from thronos_regtest_settlement import cli, witness, workflow; assert callable(cli.command_broadcast); assert callable(workflow.broadcast_transaction)'
  if ($LASTEXITCODE -ne 0) { throw 'Restored settlement modules failed the existing-venv import smoke test.' }
} finally { $env:PYTHONPATH = $oldPythonPath }
Write-Host "P1-R3 original modules restored atomically and SHA256-verified under $packageRoot"
Write-Host "Rollback evidence retained at $backupRoot"
