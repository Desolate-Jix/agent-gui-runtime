[CmdletBinding()]
param(
    [ValidateSet('studio', 'agent')][string]$Mode = 'studio',
    [string]$DataRoot,
    [int]$Port = -1,
    [string]$TokenEnv = 'AGENT_GUI_MCP_TOKEN',
    [string]$DecisionProfile,
    [switch]$AllowLocalInput,
    [switch]$Check,
    [switch]$ShowPaths
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv-agent\Scripts\python.exe'
if ($env:AGENT_GUI_PYTHON) { $python = $env:AGENT_GUI_PYTHON }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run scripts\setup_function_learning.ps1 to prepare the Function Learning environment.'
}
$arguments = @('-I', '-B', '-X', 'utf8', (Join-Path $PSScriptRoot 'start_function_learning.py'),
    '--mode', $Mode, '--token-env', $TokenEnv)
if ($DataRoot) { $arguments += @('--data-root', $DataRoot) }
if ($DecisionProfile) { $arguments += @('--decision-profile', $DecisionProfile) }
if ($Port -ne -1) { $arguments += @('--port', [string]$Port) }
if ($AllowLocalInput) { $arguments += '--allow-local-input' }
if ($Check) { $arguments += '--check' }
if ($ShowPaths) { $arguments += '--show-paths' }
& $python @arguments
if ($LASTEXITCODE -ne 0) { throw "Function Learning stopped (exit $LASTEXITCODE). See the error above." }
