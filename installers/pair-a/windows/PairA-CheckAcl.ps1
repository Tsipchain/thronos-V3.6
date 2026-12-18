#requires -Version 5.1
function Assert-PairProtectedPath([string]$Path, [switch]$Recurse) {
    $allowed = @('S-1-5-18','S-1-5-32-544')
    try {
        $allowed += ([Security.Principal.NTAccount]'NT SERVICE\TrustedInstaller').Translate([Security.Principal.SecurityIdentifier]).Value
    } catch { }
    $mask = [Security.AccessControl.FileSystemRights]::WriteData -bor
            [Security.AccessControl.FileSystemRights]::AppendData -bor
            [Security.AccessControl.FileSystemRights]::WriteAttributes -bor
            [Security.AccessControl.FileSystemRights]::WriteExtendedAttributes -bor
            [Security.AccessControl.FileSystemRights]::Delete -bor
            [Security.AccessControl.FileSystemRights]::DeleteSubdirectoriesAndFiles -bor
            [Security.AccessControl.FileSystemRights]::ChangePermissions -bor
            [Security.AccessControl.FileSystemRights]::TakeOwnership
    $queue = New-Object 'System.Collections.Generic.Queue[string]'
    $queue.Enqueue([IO.Path]::GetFullPath($Path))
    while ($queue.Count -gt 0) {
        $item = Get-Item -LiteralPath $queue.Dequeue() -Force
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse point rejected.' }
        $acl = Get-Acl -LiteralPath $item.FullName
        if ($allowed -notcontains $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value) { throw 'Untrusted owner.' }
        foreach ($ace in $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
            if ($ace.AccessControlType -eq 'Allow' -and ($ace.FileSystemRights -band $mask) -and
                $allowed -notcontains $ace.IdentityReference.Value) { throw 'Untrusted write access.' }
        }
        if ($Recurse -and $item.PSIsContainer) {
            foreach ($child in Get-ChildItem -LiteralPath $item.FullName -Force) { $queue.Enqueue($child.FullName) }
        }
    }
}
function Assert-PairParents([string]$Path) {
    $item = Get-Item -LiteralPath ([IO.Path]::GetFullPath($Path)) -Force
    if (-not $item.PSIsContainer) { $item = $item.Directory }
    Assert-PairProtectedPath $item.FullName
    while ($null -ne $item.Parent -and $null -ne $item.Parent.Parent) {
        $item = $item.Parent
        Assert-PairProtectedPath $item.FullName
    }
}
