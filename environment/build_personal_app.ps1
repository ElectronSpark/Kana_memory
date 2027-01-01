[CmdletBinding()]
param(
    [ValidateSet('create','build','package')]
    [string]$Stage = 'build',
    [Parameter(Mandatory)][string]$IdentityFile,
    [Parameter(Mandatory)][string]$ContentRoot,
    [string]$ToolchainRoot = '',
    [string]$Python = ''
)
# A personal package from a clean public tree: the public code, the private content laid over it and the personal
# identity given as data. Both stay outside the tree; run_app.ps1 applies them to the build copy in the toolchain.
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'run_app.ps1') -Stage $Stage -ToolchainRoot $ToolchainRoot -Python $Python `
    -IdentityFile $IdentityFile -ContentRoot $ContentRoot
if ($LASTEXITCODE -ne 0) { throw 'Personal app build failed.' }
