# Install the built zhproof WPS add-in into the per-user offline add-in directory.
# Usage: powershell -ExecutionPolicy Bypass -File scripts/install-local.ps1
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $root "dist"
if (-not (Test-Path $dist)) {
    throw "Missing dist. Run npm.cmd run build in wps-addin first."
}

$package = Get-Content (Join-Path $root "package.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$name = [string]$package.name
$version = [string]$package.version
$targetName = "${name}_${version}"

$jsaddons = Join-Path $env:APPDATA "kingsoft\wps\jsaddons"
$target = Join-Path $jsaddons $targetName
New-Item -ItemType Directory -Force -Path $target | Out-Null
Copy-Item (Join-Path $dist "*") $target -Recurse -Force

# The taskpane HTML references ../.debugTemp/wpsjsrpcsdk.js.
$sdk = Join-Path $root "node_modules\wpsjs-rpc-sdk-new\wpsjsrpcsdk.js"
$sdkDir = Join-Path $target ".debugTemp"
New-Item -ItemType Directory -Force -Path $sdkDir | Out-Null
if (Test-Path $sdk) {
    Copy-Item $sdk (Join-Path $sdkDir "wpsjsrpcsdk.js") -Force
} else {
    Write-Warning "wpsjsrpcsdk.js not found: $sdk"
}

$publish = Join-Path $jsaddons "publish.xml"
if (Test-Path $publish) {
    Copy-Item $publish "${publish}.bak" -Force
}
$xml = @"
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<jsplugins>
  <jsplugin name="$name" type="wps" url="$targetName" version="$version" enable="enable_dev" install="null" customDomain=""/>
</jsplugins>
"@
$xml | Set-Content $publish -Encoding UTF8

Write-Output "INSTALLED $target"
Write-Output "PUBLISH $publish"
Write-Output "Restart WPS completely, then use the 'zhproof' ribbon tab."
