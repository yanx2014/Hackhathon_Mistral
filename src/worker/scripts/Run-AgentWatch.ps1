[CmdletBinding()]
param(
    [ValidateSet("mock", "live")]
    [string]$Mode = "mock",
    [string]$TicketId = "DEMO-1",
    [string]$Ticket = "I was charged twice for my subscription.",
    [switch]$AutoApprove  # Compatibility with older launch scripts.
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
Set-Location $ProjectRoot

if (-not (Test-Path $Python)) {
    throw "Run .\scripts\Setup-AgentWatch.ps1 first."
}

$Arguments = @("-m", "agentwatch_support.runner", "--mode", $Mode, "--ticket-id", $TicketId, "--ticket", $Ticket)
& $Python @Arguments
