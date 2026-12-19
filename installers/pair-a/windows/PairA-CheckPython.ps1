#requires -Version 5.1
function Assert-PairPython([string]$Python) {
    Assert-PairParents $Python
    Assert-PairProtectedPath $Python
    $scripts = Split-Path -Parent $Python
    $venv = Split-Path -Parent $scripts
    $cfg = Join-Path $venv 'pyvenv.cfg'
    if (!(Test-Path -LiteralPath $cfg -PathType Leaf)) { throw 'Protected virtual environment required.' }
    Assert-PairProtectedPath $venv -Recurse
    $homeLine = Get-Content -LiteralPath $cfg | Where-Object { $_ -match '^home\s*=' } | Select-Object -First 1
    if (!$homeLine) { throw 'Base interpreter not specified.' }
    $base = $homeLine.Substring($homeLine.IndexOf('=') + 1).Trim()
    Assert-PairParents $base
    Assert-PairProtectedPath $base -Recurse
}
