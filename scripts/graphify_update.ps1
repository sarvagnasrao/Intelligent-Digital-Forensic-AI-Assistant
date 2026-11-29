param([switch]$Force)

# Lead-owned incremental update of the developer code map.
# Run after a meaningful group of code changes, never on the per-prompt path.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$graph = Join-Path $root 'graphify-out\graph.json'

Push-Location $root
try {
    $args = @('update', '.')
    if ($Force) { $args += '--force' }
    & graphify @args
    if ($LASTEXITCODE -ne 0) { throw "graphify update exited $LASTEXITCODE" }
    if (-not (Test-Path $graph)) { throw "graph not found after update: $graph" }
    Get-Item $graph | Select-Object FullName, Length, LastWriteTime
}
finally {
    Pop-Location
}
