# Build the web app with the backend URL baked in, then publish it on EAS Hosting.
#   .\scripts\deploy_web.ps1            # production (https://<your-subdomain>.expo.app)
#   .\scripts\deploy_web.ps1 -Preview   # a preview URL only, production stays as it is
param(
    [switch]$Preview,
    [string]$ApiUrl = "https://azmkh--khabarnazar-web.us-east.modal.run"
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

# EXPO_PUBLIC_* values are read when the bundle is built, not when the page runs.
$env:EXPO_PUBLIC_API_URL = $ApiUrl
Write-Host "Exporting the web build for $ApiUrl ..."
npx expo export -p web --clear
if ($LASTEXITCODE -ne 0) { throw "expo export failed" }

if ($Preview) {
    npx eas-cli@latest deploy --export-dir dist
} else {
    npx eas-cli@latest deploy --prod --export-dir dist
}
if ($LASTEXITCODE -ne 0) { throw "eas deploy failed" }
