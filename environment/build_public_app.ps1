[CmdletBinding()]
param(
    [ValidateSet('create','build','package','desktop')]
    [string]$Stage = 'build',
    [string]$ToolchainRoot = '',
    [string]$Python = ''
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'run_app.ps1') -Stage $Stage -ToolchainRoot $ToolchainRoot -Python $Python -PublicBuild
if ($LASTEXITCODE -ne 0) { throw 'Public app build failed.' }
