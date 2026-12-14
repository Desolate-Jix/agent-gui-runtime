# Supervised test setup: administrator MCP, real local input, automatic interception off.
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$ModelDirectory,
    [ValidateSet('local', 'agent_current', 'agent_delegate', 'external_api')][string]$RecognitionSource = 'local',
    [string]$DelegateProfile,
    [string]$ApiProfile,
    [string]$DataDirectory,
    [string]$Python
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if ($RecognitionSource -eq 'local' -and -not $ModelDirectory) { throw 'local requires -ModelDirectory.' }
if ($RecognitionSource -eq 'external_api' -and -not $ApiProfile) { throw 'external_api requires -ApiProfile.' }
if ($RecognitionSource -ne 'external_api' -and $ApiProfile) { throw '-ApiProfile is only valid for external_api.' }
if ($RecognitionSource -ne 'local' -and $ModelDirectory) { throw 'Agent sources do not accept -ModelDirectory.' }
if ($RecognitionSource -eq 'agent_delegate' -and [string]::IsNullOrWhiteSpace($DelegateProfile)) { throw 'agent_delegate requires -DelegateProfile.' }
if ($RecognitionSource -ne 'agent_delegate' -and $DelegateProfile) { throw '-DelegateProfile is only valid for agent_delegate.' }
if (-not $Python) {
    $environmentName = if ($RecognitionSource -eq 'local') { '.venv' } else { '.venv-agent' }
    $Python = Join-Path (Join-Path $root $environmentName) 'Scripts\python.exe'
}
if ($PSCmdlet.ShouldProcess($root, 'Generate ADMINISTRATOR MCP configuration with automatic interception OFF')) {
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Python not found. Run setup_instant.ps1 first or supply -Python.' }
    $legacy = Join-Path (Split-Path -Parent $root) 'AgentReviewInstantData'
    $learning = Join-Path $PSScriptRoot 'start_function_learning.py'
    if (-not $DataDirectory) {
        $DataDirectory = $legacy
        # Existing execution data and instant-only bundles keep their original
        # location. New installations share the workbench's default library.
        if ((Test-Path -LiteralPath $learning -PathType Leaf) -and -not (Test-Path -LiteralPath $legacy)) {
            $selected = & $Python -I -B $learning --print-default-data-root
            if ($LASTEXITCODE -ne 0 -or -not $selected) { throw 'Could not determine the Function Learning data directory.' }
            $DataDirectory = ConvertFrom-Json -InputObject $selected
        }
    }
    $arguments = @((Join-Path $PSScriptRoot 'configure_instant_mcp.py'), '--python', $Python,
        '--recognition-source', $RecognitionSource, '--data-dir', $DataDirectory, '--enable-local-input', '--administrator')
    if ($ModelDirectory) { $arguments += @('--model-directory', $ModelDirectory) }
    if ($DelegateProfile) { $arguments += @('--delegate-profile', $DelegateProfile) }
    if ($ApiProfile) { $arguments += @('--api-profile', $ApiProfile) }
    & $Python @arguments
    if ($LASTEXITCODE -ne 0) { throw "Configuration failed (exit $LASTEXITCODE)." }
    if (Test-Path -LiteralPath $learning -PathType Leaf) {
        $path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDirectory)
        Write-Host ("To share the Agent library, run .\scripts\setup_function_learning.ps1 -DataRoot '" + $path.Replace("'", "''") + "'")
    }
    Write-Host 'Merge the single agent-review-instant entry into your Agent, then reconnect and confirm UAC.'
    Write-Host 'WARNING: supervised test mode; automatic safety interception is OFF; keyboard/mouse operations are real.'
}
