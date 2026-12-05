[CmdletBinding()]
param(
    [ValidateSet("mock", "live")]
    [string]$EvaluationMode = "mock",
    [switch]$ClickHouseIntegration
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
Set-Location $ProjectRoot

if (-not (Test-Path $Python)) {
    throw "Run .\scripts\Setup-AgentWatch.ps1 first."
}

if ($ClickHouseIntegration) { $env:AGENTWATCH_CLICKHOUSE_INTEGRATION = "1" }
& $Python -m pytest -q tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $Python evaluate_agent.py --mode $EvaluationMode --output "evaluation_results.$EvaluationMode.json"
exit $LASTEXITCODE
