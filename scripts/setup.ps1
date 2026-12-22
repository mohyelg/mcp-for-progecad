<#
Portable setup for progeCAD MCP (Windows PowerShell 5.1+).

  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1            # create .venv, install, run offline tests
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -SkipTests

For working on the source. To just use the server, see README.md.
The environment goes into .venv\ here. No MCP client config, registry key or
progeCAD setting is written. Drawings go to %LOCALAPPDATA%\progecad-mcp at run time.
At the end it PRINTS the JSON snippet to paste into your MCP client yourself.
Requires Python 3.10 or newer on PATH (py launcher or python) or uv.
#>
param([switch]$SkipTests)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$venvPy = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        uv venv .venv --python 3.12
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        py -3 -m venv .venv
    } else {
        python -m venv .venv
    }
}
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv pip install --python $venvPy -e ".[dev]"
} else {
    & $venvPy -m pip install --upgrade pip
    & $venvPy -m pip install -e ".[dev]"
}
if ($LASTEXITCODE -ne 0) { throw "install failed" }

if (-not $SkipTests) {
    & $venvPy -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "offline tests failed" }
    & $venvPy scripts\smoke_mcp.py
    if ($LASTEXITCODE -ne 0) { throw "MCP smoke test failed" }
}

$snippet = @{
    mcpServers = @{
        progecad = @{
            command = (Join-Path $root '.venv\Scripts\progecad-mcp.exe')
            args    = @()
        }
    }
} | ConvertTo-Json -Depth 5
Write-Host ""
Write-Host "Setup OK. Add this to your MCP client configuration yourself (not written automatically):" -ForegroundColor Green
Write-Host $snippet
Write-Host ""
Write-Host "Check this PC:   .venv\Scripts\progecad-mcp.exe --doctor"
Write-Host "Live validation: .venv\Scripts\progecad-mcp.exe validate   (start progeCAD first, or add --launch)"
