[CmdletBinding()]
param(
    [string]$BootstrapPython = 'python.exe',
    [string]$ToolRoot = ''
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$sourceRoot = Split-Path -Parent $projectRoot
$defaultRoot = Join-Path (Split-Path -Parent $sourceRoot) 'KanaMemory-Build'
$buildRoot = if ($env:KM_BUILD_ROOT) { $env:KM_BUILD_ROOT } else { $defaultRoot }

function Test-KanaPathInside {
    param([string]$Child, [string]$Parent)
    return ($Child.TrimEnd('\') + '\').StartsWith($Parent.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Resolve-KanaExternalRoot {
    param([string]$Path)
    if ($Path -notmatch '^[A-Za-z]:[\\/]') { throw 'Use an absolute local drive path for build output.' }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if ($full.Length -le 2 -or (Test-KanaPathInside $full $sourceRoot) -or (Test-KanaPathInside $sourceRoot $full)) {
        throw 'Build output must be separate from the source repositories.'
    }
    for ($cursor = $full; $cursor; $cursor = [IO.Path]::GetDirectoryName($cursor)) {
        if (Test-Path -LiteralPath $cursor) {
            $entry = Get-Item -LiteralPath $cursor -Force -ErrorAction Stop
            if (-not $entry.PSIsContainer -or ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Build path contains a file, link or junction: $cursor"
            }
        }
    }
    return $full
}
if (-not $ToolRoot) { $ToolRoot = $buildRoot }
$toolPath = Resolve-KanaExternalRoot $ToolRoot
if ($toolPath -match '[^\x00-\x7F]|\s') {
    throw 'Python ToolRoot must be a local ASCII path without spaces. The separate Android SDK build root must also be short.'
}
# Windows PowerShell 5.1 drops double quotes inside native arguments, so Python code passed with -c uses none.
function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    $ErrorActionPreference = 'Continue'   # 5.1 treats progress text on stderr as an error when output is redirected
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed with exit code $LASTEXITCODE : $Executable" }
}
$workRoot = $toolPath
foreach ($leaf in @('uv-cache', 'python', '.bootstrap', '.bootstrap\Scripts', '.venv', '.venv\Scripts',
                     '.venv\Lib\site-packages', 'pip', 'tmp', 'home\AppData\Roaming', 'home\AppData\Local')) {
    [void](Resolve-KanaExternalRoot (Join-Path $toolPath $leaf))
}
$bootstrapExe = (Get-Command -Name $BootstrapPython -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
if (-not $bootstrapExe -or (Test-KanaPathInside $bootstrapExe $sourceRoot)) {
    throw 'Specify a local bootstrap Python executable outside the source repositories.'
}
$BootstrapPython = $bootstrapExe
$homePath = Join-Path $workRoot 'home'
$tmpPath = Join-Path $workRoot 'tmp'
$localEnvironment = @{
    PYTHONDONTWRITEBYTECODE = '1'
    PIP_CACHE_DIR = Join-Path $workRoot 'pip'
    UV_CACHE_DIR = Join-Path $workRoot 'uv-cache'
    TEMP = $tmpPath
    TMP = $tmpPath
    TMPDIR = $tmpPath
    HOME = $homePath
    USERPROFILE = $homePath
    APPDATA = Join-Path $homePath 'AppData\Roaming'
    LOCALAPPDATA = Join-Path $homePath 'AppData\Local'
}
foreach ($folder in @($tmpPath, $localEnvironment.APPDATA, $localEnvironment.LOCALAPPDATA)) {
    [void][IO.Directory]::CreateDirectory($folder)
}
# Scope cache paths, Python bytecode and temporary files to this invocation.
$previous = @{}
foreach ($name in $localEnvironment.Keys) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
Push-Location -LiteralPath $workRoot
try {
    foreach ($name in $localEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $localEnvironment[$name], 'Process')
    }
    $cachePath = Join-Path $toolPath 'uv-cache'
    $pythonPath = Join-Path $toolPath 'python'
    $bootstrapPath = Join-Path $toolPath '.bootstrap'
    $venvPath = Join-Path $toolPath '.venv'
    $uvPath = Join-Path $bootstrapPath 'Scripts\uv.exe'
    if (-not (Test-Path -LiteralPath $uvPath)) {
        Invoke-Checked $BootstrapPython @('-B','-X','utf8','-m','venv','--without-pip',$bootstrapPath)
        $bootstrapTarget = Join-Path $bootstrapPath 'Scripts\python.exe'
        Invoke-Checked $BootstrapPython @('-B','-X','utf8','-m','pip','--python',$bootstrapTarget,'install','uv==0.13.0','--disable-pip-version-check')
    }
    Invoke-Checked $uvPath @('python','install','3.13.16','--install-dir',$pythonPath,'--no-bin','--no-registry','--cache-dir',$cachePath)
    $managedPython = Join-Path $pythonPath 'cpython-3.13.16-windows-x86_64-none\python.exe'
    if (-not (Test-Path -LiteralPath $managedPython)) { throw "Managed interpreter not found: $managedPython" }
    if (-not (Test-Path -LiteralPath (Join-Path $venvPath 'Scripts\python.exe'))) {
        Invoke-Checked $uvPath @('venv','--python',$managedPython,'--cache-dir',$cachePath,$venvPath)
    }
    $targetPython = Join-Path $venvPath 'Scripts\python.exe'
    $interpreterCheck = & $targetPython -B -X utf8 -c 'import sys,json; print(json.dumps(dict(version=list(sys.version_info[:3]),base=sys.base_prefix)))'
    if ($LASTEXITCODE -ne 0) { throw 'Existing .venv cannot start; preserve it and choose another project environment.' }
    $interpreterState = $interpreterCheck | ConvertFrom-Json
    if (($interpreterState.version -join '.') -ne '3.13.16') { throw 'Existing .venv is not Python 3.13.16; it was not changed.' }
    $expectedBase = [IO.Path]::GetFullPath((Split-Path $managedPython -Parent)).TrimEnd('\')
    $actualBase = [IO.Path]::GetFullPath($interpreterState.base).TrimEnd('\')
    if ($actualBase -ne $expectedBase) { throw "Existing .venv uses $actualBase. Re-run with the ToolRoot used to create it; it was not replaced." }
    $requirements = Join-Path $PSScriptRoot 'windows-py313.lock.txt'
    Invoke-Checked $uvPath @('pip','sync','--python',$targetPython,'--cache-dir',$cachePath,'--link-mode','copy',$requirements)
    Invoke-Checked $targetPython @('-B','-X','utf8',(Join-Path $projectRoot 'tools/build_environment.py'),'--host')
    Invoke-Checked $targetPython @('-B','-X','utf8','-c','import sys,sqlite3,importlib.metadata as m; print(sys.version); print({p:m.version(p) for p in ''briefcase toga fsrs jsonschema''.split()}); print(sqlite3.sqlite_version)')
    Write-Output "Preparation environment ready: $targetPython"
} finally {
    Pop-Location
    foreach ($name in $previous.Keys) {
        if ($null -eq $previous[$name]) {
            Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
        }
    }
}
