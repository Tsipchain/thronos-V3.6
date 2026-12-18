#requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$ReleaseDirectory,
    [switch]$Apply
)
$ErrorActionPreference = 'Stop'
if (-not $Apply) { throw 'Explicit -Apply required.' }
$sourcePath = [IO.Path]::GetFullPath($Source)
$root = [IO.Path]::GetFullPath($ReleaseDirectory)
if (-not (Test-Path -LiteralPath $root -PathType Container)) { throw 'Protected release directory must already exist.' }
. (Join-Path $PSScriptRoot 'PairA-CheckAcl.ps1')
Assert-PairProtectedPath $root
$manifestPath = Join-Path $sourcePath 'manifest.json'
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
if ($manifest.profile -ne 'thronos-pair-a-ops-v1' -or $manifest.platform -ne 'windows') { throw 'Invalid manifest.' }
$id = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
$target = Join-Path $root $id
if (Test-Path -LiteralPath $target) { throw 'Release already exists; verify it before reuse.' }
$stage = Join-Path $root ('.stage-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    foreach ($entry in $manifest.files.PSObject.Properties) {
        $name = $entry.Name
        if ($name -match '[\\:]' -or $name -match '(^|/)\.\.(/|$)' -or $name.StartsWith('/')) { throw 'Invalid path.' }
        $src = Join-Path $sourcePath $name
        $item = Get-Item -LiteralPath $src
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse point rejected.' }
        $dest = Join-Path $stage $name
        New-Item -ItemType Directory -Path ([IO.Path]::GetDirectoryName($dest)) -Force | Out-Null
        Copy-Item -LiteralPath $src -Destination $dest
        if ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw 'Digest mismatch.' }
    }
    Copy-Item -LiteralPath $manifestPath -Destination (Join-Path $stage 'manifest.json')
    if ((Get-FileHash -LiteralPath (Join-Path $stage 'manifest.json') -Algorithm SHA256).Hash.ToLowerInvariant() -ne $id) { throw 'Manifest changed.' }
    Move-Item -LiteralPath $stage -Destination $target
    Assert-PairProtectedPath $target -Recurse
    Write-Output $target
} catch {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    throw
}
