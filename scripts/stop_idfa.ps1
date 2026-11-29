param(
    [switch]$IncludeOllama
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

# A PID or port alone does not establish that a process is still the one
# launched by this checkout. In particular, a reused PID or an externally
# started service must not be terminated. Until process-lifetime ownership is
# recorded and verified, leave services running rather than risk case data or
# another application's work. The GUI can be closed separately.
Write-Warn "Automatic service shutdown is unavailable: process ownership cannot be verified safely."
Write-Host "No services were stopped. Close the IDFA window normally; leave shared services running." -ForegroundColor Yellow
Write-Host "If a service must be stopped, inspect its owner and logs first; do not terminate an unknown process." -ForegroundColor Yellow
if ($IncludeOllama) {
    Write-Warn "The -IncludeOllama request was not applied because ownership is uncertain."
}
exit 1
