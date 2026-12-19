#requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$Kit,
    [Parameter(Mandatory=$true)][string]$Destination,
    [Parameter(Mandatory=$true)][string]$ExpectedSha256
)
$ErrorActionPreference = 'Stop'
try {
    if ((Get-FileHash -LiteralPath $Kit -Algorithm SHA256).Hash -ne $ExpectedSha256) { throw 'Digest mismatch.' }
    $dest = Join-Path $Destination 'pair-a-disposable-session.zip'
    if ((Test-Path -LiteralPath $dest) -or (Test-Path -LiteralPath ($dest + '.sha256'))) { throw 'Destination exists.' }
    Copy-Item -LiteralPath $Kit -Destination $dest
    if ((Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash -ne $ExpectedSha256) { throw 'Copy mismatch.' }
    [IO.File]::WriteAllText(($dest + '.sha256'), ($ExpectedSha256.ToLowerInvariant() + "  pair-a-disposable-session.zip`n"), [Text.Encoding]::ASCII)
    Write-Output 'Copy verified. Transfer privately; compare the digest on Debian.'
} catch {
    Write-Error 'Session export blocked.'
    exit 1
}
