# One-command diagnostic for the project-local OpenCode routing workflow.
# Prints observed state only; no prompts are sent and no ledger is changed.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$cli = Join-Path $env:LOCALAPPDATA 'Programs\ai.opencode.desktop\resources\opencode-cli.exe'

Write-Output "project: $root"
if (Test-Path $cli) {
    Write-Output "opencode: $(& $cli --version 2>&1)"
    Write-Output "plugins:"
    & $cli plugin list 2>&1
} else {
    Write-Output "opencode CLI not found at $cli"
}

$expected = @(
    'idfa-task-handoff', 'idfa-debug-tests', 'idfa-forensic-integrity',
    'idfa-worker-access', 'idfa-storage-recovery', 'idfa-search-grounding',
    'idfa-desktop-qa', 'idfa-windows-launch', 'graphify'
)
foreach ($id in $expected) {
    $skill = Join-Path $root ".opencode\skills\$id\SKILL.md"
    Write-Output ("skill {0,-26} {1}" -f $id, $(if (Test-Path $skill) { 'present' } else { 'MISSING' }))
}

$graph = Join-Path $root 'graphify-out\graph.json'
if (Test-Path $graph) {
    $item = Get-Item $graph
    Write-Output "graph: $($item.Length) bytes, modified $($item.LastWriteTime)"
    Push-Location $root
    try {
        & graphify query 'evidence hash examination' --graph $graph --budget 300 --depth 1 2>$null | Select-Object -First 8
    }
    finally { Pop-Location }
} else {
    Write-Output 'graph: MISSING (routing will fall back to targeted source search)'
}

Write-Output 'ledger:'
$ledger = Join-Path $root 'PROJECT_STATE.yaml'
if (Test-Path $ledger) {
    Select-String -Path $ledger -Pattern '^\s*(active_task|head|next_eligible_task):' | ForEach-Object { $_.Line.Trim() }
} else { Write-Output '  MISSING' }
