param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if ($Python -eq 'python' -and (Test-Path 'runs/python-path.txt')) {
    $Python = (Get-Content -LiteralPath runs/python-path.txt -Raw).Trim()
}
& $Python -X utf8 server.py
