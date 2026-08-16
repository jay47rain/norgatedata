$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $repoRoot
$python = Join-Path $repoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Project virtual environment is missing: .venv\Scripts\python.exe'
}
$env:PYTHONPATH = Join-Path $repoRoot 'src'

& $python -m compileall -q src tests
if ($LASTEXITCODE -ne 0) {
    throw 'Python compile check failed'
}

$savedErrorActionPreference = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
$testOutput = & $python -m unittest discover -s tests -v 2>&1
$testExit = $LASTEXITCODE
$ErrorActionPreference = $savedErrorActionPreference
$testText = ($testOutput | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
Write-Output $testText
if ($testExit -ne 0) {
    throw "Required tests failed with exit code $testExit"
}
if ($testText -notmatch 'Ran\s+([1-9][0-9]*)\s+tests') {
    throw 'Required runner did not report a non-zero test count'
}
if ([int]$Matches[1] -lt 24) {
    throw "Required runner collected only $($Matches[1]) tests; expected at least 24"
}

& $python -m norgate_strategy_lab.cli anti-spin authority
if ($LASTEXITCODE -ne 0) {
    throw 'Program Goal authority validation failed'
}
& $python -m norgate_strategy_lab.cli anti-spin status
if ($LASTEXITCODE -ne 0) {
    throw 'Ledger integrity validation failed'
}
