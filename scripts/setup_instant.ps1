# Keep dependencies and caches on the installation drive. Model files stay separate.
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$ModelDirectory,
    [ValidateSet('local', 'agent_current', 'agent_delegate', 'external_api')][string]$RecognitionSource = 'local',
    [string]$DelegateProfile,
    [string]$ApiProfile,
    [string]$DataDirectory,
    [ValidateSet('3.11', '3.12')][string]$PythonVersion,
    [switch]$DownloadModel,
    [switch]$SkipEnvironment,
    [switch]$SkipConfiguration
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$agentSource = $RecognitionSource -ne 'local'
if (-not $agentSource -and $PythonVersion -and $PythonVersion -ne '3.11') { throw 'local model setup requires Python 3.11.' }
$explicitPythonVersion = $PSBoundParameters.ContainsKey('PythonVersion')
$selectedPythonVersion = if ($PythonVersion) { $PythonVersion } elseif ($agentSource) { '3.12' } else { '3.11' }
if (-not $agentSource -and -not $ModelDirectory) { throw 'local requires -ModelDirectory.' }
if ($RecognitionSource -eq 'external_api' -and -not $ApiProfile) { throw 'external_api requires -ApiProfile.' }
if ($RecognitionSource -ne 'external_api' -and $ApiProfile) { throw '-ApiProfile is only valid for external_api.' }
if ($agentSource -and ($ModelDirectory -or $DownloadModel)) { throw 'Agent sources do not accept -ModelDirectory or -DownloadModel.' }
if ($RecognitionSource -eq 'agent_delegate' -and [string]::IsNullOrWhiteSpace($DelegateProfile)) { throw 'agent_delegate requires -DelegateProfile.' }
if ($RecognitionSource -ne 'agent_delegate' -and $DelegateProfile) { throw '-DelegateProfile is only valid for agent_delegate.' }
$environmentName = if ($agentSource) { '.venv-agent' } else { '.venv' }
$environmentPath = Join-Path $root $environmentName
$python = Join-Path $environmentPath 'Scripts\python.exe'
$maintenanceLease = $null
if (-not $WhatIfPreference) {
    . (Join-Path $PSScriptRoot 'runtime_maintenance.ps1')
    $maintenanceLease = Open-RuntimeMaintenance -InstallationRoot $root
}
Push-Location $root
try {
    $installDescription = if ($agentSource) { 'Install API/Agent execution dependencies (Python 3.12 recommended; reuse existing 3.11/3.12)' } else { 'Install locked Python 3.11 runtime and local-model dependencies (large download)' }
    if (-not $SkipEnvironment -and $PSCmdlet.ShouldProcess($root, $installDescription)) {
        if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'Install uv first: https://docs.astral.sh/uv/getting-started/installation/' }
        if ($agentSource -and (Test-Path -LiteralPath $environmentPath)) {
            if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Existing Agent environment is incomplete; inspect .venv-agent before retrying.' }
            $existingPythonVersion = & $python -I -B -c "import sys; print('%s.%s' % sys.version_info[:2])"
            if ($LASTEXITCODE -ne 0 -or $existingPythonVersion -notin @('3.11', '3.12')) { throw 'Agent environment requires Python 3.11 or 3.12.' }
            if ($explicitPythonVersion -and $existingPythonVersion -ne $selectedPythonVersion) { throw 'Existing Agent environment uses another Python version; preserve it and use a separate installation for migration.' }
            $selectedPythonVersion = $existingPythonVersion
        }
        $oldCache = $env:UV_CACHE_DIR
        $oldPython = $env:UV_PYTHON_INSTALL_DIR
        try {
            $env:UV_CACHE_DIR = Join-Path $root '.setup-cache\uv'
            $env:UV_PYTHON_INSTALL_DIR = Join-Path $root '.python'
            if (-not $agentSource -or -not (Test-Path -LiteralPath $environmentPath)) {
                & uv python install $selectedPythonVersion --no-bin --no-registry
                if ($LASTEXITCODE -ne 0) { throw 'Python installation failed.' }
            }
            if ($agentSource) {
                # Leave the existing local model environment untouched.
                if (-not (Test-Path -LiteralPath $environmentPath)) {
                    & uv venv --python $selectedPythonVersion $environmentPath
                    if ($LASTEXITCODE -ne 0) { throw 'Agent environment creation failed.' }
                }
                if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Existing Agent environment is incomplete; inspect .venv-agent before retrying.' }
                $createdPythonVersion = & $python -I -B -c "import sys; print('%s.%s' % sys.version_info[:2])"
                if ($LASTEXITCODE -ne 0 -or $createdPythonVersion -ne $selectedPythonVersion) { throw 'Agent environment does not match the selected Python 3.11 or 3.12 version.' }
                & uv pip install --python $python --require-hashes --only-binary :all: -r (Join-Path $root 'requirements\agent-runtime-api-win.lock.txt')
                if ($LASTEXITCODE -ne 0) { throw 'Agent dependency installation failed.' }
            } else {
                & uv sync --frozen --group execution --group vista
                if ($LASTEXITCODE -ne 0) { throw 'Locked dependency installation failed.' }
            }
        } finally {
            $env:UV_CACHE_DIR = $oldCache
            $env:UV_PYTHON_INSTALL_DIR = $oldPython
        }
    }
    if ($DownloadModel -and $PSCmdlet.ShouldProcess($ModelDirectory, 'Download official inclusionAI/VISTA-4B assets (about 9.1 GB)')) {
        $hf = Join-Path $root '.venv\Scripts\hf.exe'
        if (-not (Test-Path -LiteralPath $hf -PathType Leaf)) { throw 'hf.exe not found; complete dependency installation first.' }
        & $hf download inclusionAI/VISTA-4B --local-dir $ModelDirectory --include '*.json' --include '*.safetensors' --include '*.jinja'
        if ($LASTEXITCODE -ne 0) { throw 'Model download incomplete; configuration was not generated.' }
    }
    # The installed execution shortcut repeats setup with a fixed default
    # directory, even when the operator already configured a different one.
    if (-not $SkipConfiguration -and $RecognitionSource -eq 'agent_current' -and $env:LOCALAPPDATA -and
        (Test-Path -LiteralPath (Join-Path $root '.component-install.json') -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'start_function_learning.py') -PathType Leaf) -and
        $DataDirectory -eq (Join-Path $env:LOCALAPPDATA 'AgentGUIRuntime\data') -and
        ((Test-Path -LiteralPath (Join-Path $root 'mcp-config.local.json')) -or
         (Test-Path -LiteralPath (Join-Path $root 'mcp-config.local.toml')))) {
        Write-Host 'Kept existing MCP configuration. Use .\scripts\setup_function_learning.ps1 -DataRoot "<Agent --data-dir>" for the same library. Run .\scripts\configure_instant.ps1 explicitly to regenerate the connection.'
        $SkipConfiguration = $true
    }
    if (-not $SkipConfiguration) {
        $configuration = @{RecognitionSource = $RecognitionSource; DataDirectory = $DataDirectory; Python = $python}
        if ($ModelDirectory) { $configuration.ModelDirectory = $ModelDirectory }
        if ($DelegateProfile) { $configuration.DelegateProfile = $DelegateProfile }
        if ($ApiProfile) { $configuration.ApiProfile = $ApiProfile }
        & (Join-Path $PSScriptRoot 'configure_instant.ps1') @configuration -WhatIf:$WhatIfPreference
    }
} finally {
    Pop-Location
    if ($null -ne $maintenanceLease) { $maintenanceLease.Dispose() }
}
