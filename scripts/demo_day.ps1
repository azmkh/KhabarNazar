# Keep one backend container running for a demo (no cold starts), or go back to scale-to-zero.
#   .\scripts\demo_day.ps1 on    # about $0.25 per hour while on, whether used or not
#   .\scripts\demo_day.ps1 off   # back to scale-to-zero (only pay while requests run + 15 min)
# Then run the warm-up:  backend\.venv\Scripts\python.exe scripts\warmup.py
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("on", "off")]
    [string]$Mode
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$env:KN_MIN_CONTAINERS = if ($Mode -eq "on") { "1" } else { "0" }
$env:PYTHONIOENCODING = "utf-8"
Write-Host "Deploying with KN_MIN_CONTAINERS=$($env:KN_MIN_CONTAINERS) ..."
& backend\.venv\Scripts\modal.exe deploy backend\modal_app.py
if ($LASTEXITCODE -ne 0) { throw "modal deploy failed" }
Remove-Item Env:KN_MIN_CONTAINERS
if ($Mode -eq "on") {
    Write-Host "Warm mode ON. Remember: .\scripts\demo_day.ps1 off  after the demo."
} else {
    Write-Host "Warm mode OFF (scale to zero)."
}
