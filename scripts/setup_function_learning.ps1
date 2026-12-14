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
$launch = @{}
if ($DataRoot) { $launch.DataRoot = $DataRoot }
$launcher = Join-Path $PSScriptRoot 'start_function_learning.ps1'
$needsSetup = -not (Test-Path -LiteralPath $python -PathType Leaf)
if ($env:AGENT_GUI_PYTHON -and $needsSetup) { throw 'AGENT_GUI_PYTHON must name an existing prepared Python executable.' }
if (-not $needsSetup) {
    try {
        & $launcher @launch -Check
    } catch {
        # Exit 3 identifies the OCR dependencies missing from older managed installations.
        if ($env:AGENT_GUI_PYTHON -or $LASTEXITCODE -ne 3) { throw }
        $needsSetup = $true
    }
}
if ($needsSetup) {
    $setup = @{RecognitionSource = 'agent_current'; SkipConfiguration = $true}
    if ($PythonVersion) { $setup.PythonVersion = $PythonVersion }
    & (Join-Path $PSScriptRoot 'setup_instant.ps1') @setup
    & $launcher @launch -Check
}
if (-not $NoLaunch) { & $launcher @launch }
