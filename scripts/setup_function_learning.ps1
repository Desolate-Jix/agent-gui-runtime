[CmdletBinding()]
param(
    [string]$DataRoot,
    [ValidateSet('3.11', '3.12')][string]$PythonVersion,
    [switch]$NoLaunch
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv-agent\Scripts\python.exe'
if ($env:AGENT_GUI_PYTHON) { $python = $env:AGENT_GUI_PYTHON }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    if ($env:AGENT_GUI_PYTHON) { throw 'AGENT_GUI_PYTHON must name an existing prepared Python executable.' }
    $setup = @{RecognitionSource = 'agent_current'; SkipConfiguration = $true}
    if ($PythonVersion) { $setup.PythonVersion = $PythonVersion }
    & (Join-Path $PSScriptRoot 'setup_instant.ps1') @setup
}
$launch = @{}
if ($DataRoot) { $launch.DataRoot = $DataRoot }
& (Join-Path $PSScriptRoot 'start_function_learning.ps1') @launch -Check
if (-not $NoLaunch) { & (Join-Path $PSScriptRoot 'start_function_learning.ps1') @launch }
