param([int]$Port = 8765)

$ErrorActionPreference = 'Stop'
$appPython = Join-Path $PSScriptRoot '.venv-integrations/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $appPython)) {
    throw 'The prepared .venv-integrations environment is missing. Install the project dependencies before launching.'
}
Push-Location $PSScriptRoot
try {
    & $appPython -m streamlit run (Join-Path $PSScriptRoot 'app.py') --server.port=$Port
}
finally {
    Pop-Location
}
