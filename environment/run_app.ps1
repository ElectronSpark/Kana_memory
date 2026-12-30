[CmdletBinding()]
param(
    [ValidateSet('create','build','package','desktop','gradle-inputs')]
    [string]$Stage = 'build',
    [string]$ToolchainRoot = '',
    [switch]$PublicBuild,
    [string]$Python = '',
    # A personal build of a clean public tree (environment/build_personal_app.ps1): both or neither.
    [string]$IdentityFile = '',
    [string]$ContentRoot = ''
)
$ErrorActionPreference = 'Stop'

function Get-PersonalAudioPolicy {
    param([string]$Python, [string]$Database, [string]$AppBuildRoot)
    $readPolicy = @'
import json, sqlite3, sys
from pathlib import Path
database = Path(sys.argv[1]).resolve()
if len(sys.argv) > 2 and sys.argv[2] and Path(sys.argv[2]).resolve() in database.parents:
    raise SystemExit('Generated app directory resolves to the source app directory.')
with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
    row = db.execute('SELECT value FROM metadata WHERE key=?', ('audio_policy',)).fetchone()
    policy = json.loads(row[0]) if row else {}
print('true' if policy.get('personal_audio_included') is True else 'false')
'@
    $policyText = & $Python -B -X utf8 -c $readPolicy $Database $AppBuildRoot
    if ($LASTEXITCODE -ne 0 -or "$policyText" -notin @('true', 'false')) {
        throw 'Cannot read source content audio policy. Prepare the content resources before building.'
    }
    return "$policyText" -eq 'true'
}

function Assert-SafeGeneratedPath {
    param([string]$Path, [string]$AppRoot)
    $rootPath = [IO.Path]::GetFullPath($AppRoot).TrimEnd([IO.Path]::DirectorySeparatorChar)
    $fullPath = [IO.Path]::GetFullPath($Path)
    if ($fullPath -ne $rootPath -and -not $fullPath.StartsWith(
            $rootPath + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Generated path escapes the exact app build root: $fullPath"
    }
    # AppRoot is the explicitly selected generated checkout boundary. Check it
    # and every relative component for reparse points, never following a link
    # out of that root. Its ancestors may include a Documents junction
    # outside the relative cleanup targets.
    $cursorPath = $fullPath
    while ($cursorPath) {
        $entry = Get-Item -LiteralPath $cursorPath -Force -ErrorAction SilentlyContinue
        if ($entry -and ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Generated resource path contains a link or junction: $cursorPath"
        }
        if ($cursorPath -eq $rootPath) { break }
        $cursorPath = [IO.Path]::GetDirectoryName($cursorPath)
    }
    return $fullPath
}

function Remove-PublicBuildPersonalAudio {
    param([string]$AppBuildRoot, [bool]$PersonalAudioIncluded)
    if ($PersonalAudioIncluded) { return 0 }
    $rootPath = Assert-SafeGeneratedPath -Path $AppBuildRoot -AppRoot $AppBuildRoot
    $relativeMedia = @(
        'src/kanamemory/resources/media',
        'build/kanamemory/android/gradle/app/src/main/python/kanamemory/resources/media',
        'build/kanamemory/android/gradle/app/build/python/sources/debug/kanamemory/resources/media',
        'build/kanamemory/android/gradle/app/build/python/sources/release/kanamemory/resources/media'
    )
    $pending = @()
    foreach ($relative in $relativeMedia) {
        $mediaPath = Assert-SafeGeneratedPath -Path (Join-Path $rootPath $relative) -AppRoot $rootPath
        if (-not (Test-Path -LiteralPath $mediaPath)) { continue }
        if (-not (Test-Path -LiteralPath $mediaPath -PathType Container)) { throw "Media directory is not a directory: $mediaPath" }
        # No recursion and no SDK-wide search: only these four generated copies.
        foreach ($entry in @(Get-ChildItem -LiteralPath $mediaPath -Filter 'chinese-qieyun-*.mp3' -Force)) {
            $targetPath = Assert-SafeGeneratedPath -Path $entry.FullName -AppRoot $rootPath
            if ($entry.PSIsContainer -or [IO.Path]::GetDirectoryName($targetPath) -ne $mediaPath) {
                throw "Unsafe personal audio cleanup target: $targetPath"
            }
            $pending += $targetPath
        }
    }
    # Validate the complete set before deleting the first file, then recheck at use.
    foreach ($targetPath in $pending) {
        $checkedPath = Assert-SafeGeneratedPath -Path $targetPath -AppRoot $rootPath
        Remove-Item -LiteralPath $checkedPath -Force
    }
    return $pending.Count
}

function Get-SafeResourceFiles {
    param([string]$ResourceRoot, [string]$Boundary)
    $resourcePath = Assert-SafeGeneratedPath -Path $ResourceRoot -AppRoot $Boundary
    $files = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
    if (-not (Test-Path -LiteralPath $resourcePath)) { return ,$files }
    if (-not (Test-Path -LiteralPath $resourcePath -PathType Container)) {
        throw "Resource root is not a directory: $resourcePath"
    }
    $directories = [Collections.Generic.Queue[string]]::new()
    $directories.Enqueue($resourcePath)
    while ($directories.Count -gt 0) {
        $directory = $directories.Dequeue()
        [void](Assert-SafeGeneratedPath -Path $directory -AppRoot $Boundary)
        # Do not use -Recurse: validate every child before entering a directory.
        foreach ($entry in @(Get-ChildItem -LiteralPath $directory -Force)) {
            $checked = [IO.Path]::GetFullPath($entry.FullName)
            if ([IO.Path]::GetDirectoryName($checked) -ne $directory -or -not $checked.StartsWith(
                    $resourcePath.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar,
                    [StringComparison]::OrdinalIgnoreCase)) {
                throw "Resource child escapes the validated directory: $checked"
            }
            # Ancestors were just checked at dequeue. Inspect each child once,
            # rather than re-reading the same deep Gradle ancestors per asset.
            $actual = Get-Item -LiteralPath $checked -Force -ErrorAction Stop
            if ($actual.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Resource path contains a link or junction: $checked"
            }
            if ($actual.PSIsContainer) {
                $directories.Enqueue($checked)
            } else {
                $relative = $checked.Substring($resourcePath.TrimEnd([IO.Path]::DirectorySeparatorChar).Length + 1)
                $files.Add($relative, $checked)
            }
        }
    }
    return ,$files
}

function Remove-StaleGeneratedResources {
    param([string]$AppBuildRoot, [string]$SourceResources)
    $rootPath = Assert-SafeGeneratedPath -Path $AppBuildRoot -AppRoot $AppBuildRoot
    $sourcePath = Assert-SafeGeneratedPath -Path $SourceResources -AppRoot $SourceResources
    $separator = [IO.Path]::DirectorySeparatorChar
    $rootPath = $rootPath.TrimEnd($separator)
    $sourcePath = $sourcePath.TrimEnd($separator)
    if ($rootPath -eq $sourcePath -or $sourcePath.StartsWith($rootPath + $separator, [StringComparison]::OrdinalIgnoreCase) -or
            $rootPath.StartsWith($sourcePath + $separator, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Source resources and generated app root must be separate, non-overlapping directories.'
    }
    if (-not (Test-Path -LiteralPath $sourcePath -PathType Container)) {
        throw 'Source resources are missing; refusing to remove generated resources.'
    }
    $sourceFiles = Get-SafeResourceFiles -ResourceRoot $sourcePath -Boundary $sourcePath
    $relativeResources = @(
        'src/kanamemory/resources',
        'build/kanamemory/android/gradle/app/src/main/python/kanamemory/resources',
        'build/kanamemory/android/gradle/app/build/python/sources/debug/kanamemory/resources',
        'build/kanamemory/android/gradle/app/build/python/sources/release/kanamemory/resources'
    )
    $pending = [Collections.Generic.List[string]]::new()
    foreach ($relative in $relativeResources) {
        $resourcePath = Assert-SafeGeneratedPath -Path (Join-Path $rootPath $relative) -AppRoot $rootPath
        $generatedFiles = Get-SafeResourceFiles -ResourceRoot $resourcePath -Boundary $rootPath
        foreach ($entry in $generatedFiles.GetEnumerator()) {
            if (-not $sourceFiles.ContainsKey($entry.Key)) { $pending.Add($entry.Value) }
        }
    }
    # All four inventories must pass before deleting anything. Retain empty
    # directories and remove only individually checked files, never subtrees.
    foreach ($targetPath in $pending) {
        $checkedPath = Assert-SafeGeneratedPath -Path $targetPath -AppRoot $rootPath
        if (-not (Test-Path -LiteralPath $checkedPath -PathType Leaf)) {
            throw "Resource cleanup target changed after validation: $checkedPath"
        }
        Remove-Item -LiteralPath $checkedPath -Force
    }
    return $pending.Count
}

function Get-SafeModuleFiles {
    param([string]$PackageRoot, [string]$Boundary)
    $packagePath = Assert-SafeGeneratedPath -Path $PackageRoot -AppRoot $Boundary
    $files = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::OrdinalIgnoreCase)
    if (-not (Test-Path -LiteralPath $packagePath)) { return ,$files }
    if (-not (Test-Path -LiteralPath $packagePath -PathType Container)) { throw "Python package is not a directory: $packagePath" }
    # Runtime modules are flat. Inspect only the package and its Python cache;
    # never enter resources, native code, dependencies or arbitrary subtrees.
    foreach ($directory in @($packagePath, (Join-Path $packagePath '__pycache__'))) {
        $checkedDirectory = Assert-SafeGeneratedPath -Path $directory -AppRoot $Boundary
        if (-not (Test-Path -LiteralPath $checkedDirectory)) { continue }
        if (-not (Test-Path -LiteralPath $checkedDirectory -PathType Container)) { throw "Python cache is not a directory: $checkedDirectory" }
        foreach ($entry in @(Get-ChildItem -LiteralPath $checkedDirectory -Force)) {
            if ($entry.Extension -notin @('.py', '.pyc')) { continue }
            $checked = Assert-SafeGeneratedPath -Path $entry.FullName -AppRoot $Boundary
            if ($entry.PSIsContainer -or [IO.Path]::GetDirectoryName($checked) -ne $checkedDirectory) {
                throw "Unsafe Python module cleanup target: $checked"
            }
            $relative = $checked.Substring($packagePath.TrimEnd([IO.Path]::DirectorySeparatorChar).Length + 1)
            $files.Add($relative, $checked)
        }
    }
    return ,$files
}

function Remove-StaleGeneratedModules {
    param([string]$AppBuildRoot, [string]$SourcePackage)
    $rootPath = Assert-SafeGeneratedPath -Path $AppBuildRoot -AppRoot $AppBuildRoot
    $sourcePath = Assert-SafeGeneratedPath -Path $SourcePackage -AppRoot $SourcePackage
    $separator = [IO.Path]::DirectorySeparatorChar
    $rootPath = $rootPath.TrimEnd($separator)
    $sourcePath = $sourcePath.TrimEnd($separator)
    if ($rootPath -eq $sourcePath -or $sourcePath.StartsWith($rootPath + $separator, [StringComparison]::OrdinalIgnoreCase) -or
            $rootPath.StartsWith($sourcePath + $separator, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Source Python package and generated app root must be separate, non-overlapping directories.'
    }
    $sourceFiles = Get-SafeModuleFiles -PackageRoot $sourcePath -Boundary $sourcePath
    if (-not $sourceFiles.ContainsKey('__init__.py')) {
        throw 'Source Python package is missing or has no __init__.py; refusing module cleanup.'
    }
    $relativePackages = @(
        'src/kanamemory',
        'build/kanamemory/android/gradle/app/src/main/python/kanamemory',
        'build/kanamemory/android/gradle/app/build/python/sources/debug/kanamemory',
        'build/kanamemory/android/gradle/app/build/python/sources/release/kanamemory'
    )
    $pending = [Collections.Generic.List[string]]::new()
    foreach ($relative in $relativePackages) {
        $packagePath = Assert-SafeGeneratedPath -Path (Join-Path $rootPath $relative) -AppRoot $rootPath
        $generatedFiles = Get-SafeModuleFiles -PackageRoot $packagePath -Boundary $rootPath
        foreach ($entry in $generatedFiles.GetEnumerator()) {
            $sourceRelative = $entry.Key
            if ([IO.Path]::GetExtension($sourceRelative) -eq '.pyc') {
                if ([IO.Path]::GetDirectoryName($sourceRelative) -eq '__pycache__') {
                    # PEP 3147/488 cache files map to their source module, not
                    # to possibly retired cache files in the source checkout.
                    $stem = [IO.Path]::GetFileNameWithoutExtension($sourceRelative)
                    $stem = $stem -replace '\.opt-\d+$', '' -replace '\.[^.]+$', ''
                    $sourceRelative = $stem + '.py'
                } else { $sourceRelative = [IO.Path]::ChangeExtension($sourceRelative, '.py') }
            }
            if (-not $sourceFiles.ContainsKey($sourceRelative)) { $pending.Add($entry.Value) }
        }
    }
    # Validate all four inventories before the first deletion. Delete files
    # individually, rechecking links at use; retain even empty directories.
    foreach ($targetPath in $pending) {
        $checkedPath = Assert-SafeGeneratedPath -Path $targetPath -AppRoot $rootPath
        if (-not (Test-Path -LiteralPath $checkedPath -PathType Leaf)) {
            throw "Module cleanup target changed after validation: $checkedPath"
        }
        Remove-Item -LiteralPath $checkedPath -Force
    }
    return $pending.Count
}

function Assert-PackagedAudioPolicy {
    param([string]$Python, [string]$Apk, [string]$SourceDatabase, [bool]$PersonalAudioIncluded)
    $checkPackage = @'
import hashlib, io, json, sqlite3, sys, zipfile
from pathlib import PurePosixPath
apk, database, private = sys.argv[1:]
with zipfile.ZipFile(apk) as outer:
    with zipfile.ZipFile(io.BytesIO(outer.read('assets/chaquopy/app.imy'))) as inner:
        raw = inner.read('kanamemory/resources/content.sqlite3')
        if hashlib.sha256(raw).digest() != hashlib.sha256(open(database, 'rb').read()).digest():
            raise SystemExit('APK content database is stale; rebuild before packaging.')
        if private != 'true':
            stale = [n for n in inner.namelist() if PurePosixPath(n).name.lower().startswith('chinese-qieyun-')
                     and PurePosixPath(n).suffix.lower() == '.mp3']
            if stale:
                raise SystemExit('Public APK contains leftover personal audio: ' + ', '.join(stale[:3]))
            db = sqlite3.connect(':memory:')
            db.deserialize(raw)
            row = db.execute('SELECT value FROM metadata WHERE key=?', ('audio_policy',)).fetchone()
            policy = json.loads(row[0]) if row else {}
            db.close()
            if policy.get('personal_audio_included') or policy.get('contains_audio_without_public_redistribution_clearance'):
                raise SystemExit('Public APK contains a personal-use audio database.')
'@
    $personalText = if ($PersonalAudioIncluded) { 'true' } else { 'false' }
    & $Python -B -X utf8 -c $checkPackage $Apk $SourceDatabase $personalText
    if ($LASTEXITCODE -ne 0) {
        throw 'APK audio policy check failed. Run run_app.ps1 -Stage build, then -Stage package with the same ToolchainRoot; do not reuse the old APK.'
    }
}

function Assert-PackagedBuildIdentity {
    param([string]$Python, [string]$Apk, [string]$AppSource, [string]$IdentityTool, [string]$SdkRoot)
    $buildTools = Join-Path $SdkRoot 'build-tools'
    $aapt = Get-ChildItem -LiteralPath $buildTools -Directory -ErrorAction Stop |
        Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
        Sort-Object { [version]$_.Name } -Descending |
        ForEach-Object { Join-Path $_.FullName 'aapt.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $aapt) { throw 'Android aapt missing; cannot verify APK build identity.' }
    & $Python -B -X utf8 $IdentityTool verify-apk $AppSource --apk $Apk --aapt $aapt --native-ui @identityArgs | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'APK build identity check failed; rebuild the current app version.' }
}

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
if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'clean-source-manifest.json') -PathType Leaf)) {
    throw 'Missing clean-source-manifest.json at the app repository root.'
}
$PersonalOverlay = [bool]($IdentityFile -or $ContentRoot)
if ($PersonalOverlay -and ($PublicBuild -or -not ($IdentityFile -and $ContentRoot))) {
    throw 'Supply both -IdentityFile and -ContentRoot for a full build. The public demo takes neither.'
}
$PublicBuild = -not $PersonalOverlay
$buildProfile = if ($PublicBuild) { 'demo' } else { 'full' }
$buildRoot = Resolve-KanaExternalRoot $buildRoot
if (-not $ToolchainRoot) { $ToolchainRoot = Join-Path $buildRoot "$buildProfile\toolchain" }
$ToolchainRoot = Resolve-KanaExternalRoot $ToolchainRoot
if ($Stage -ne 'desktop' -and ($ToolchainRoot -match '[^\x00-\x7F]|\s' -or $ToolchainRoot.Length -gt 65)) {
    throw 'Android ToolchainRoot must be an ASCII path without spaces, at most 65 characters.'
}
if (Test-KanaPathInside $ToolchainRoot ([IO.Path]::GetTempPath())) {
    throw 'Choose a persistent toolchain outside the temporary directory.'
}
if (-not $Python) { $Python = Join-Path $buildRoot '.venv\Scripts\python.exe' }
$projectPython = [IO.Path]::GetFullPath($Python)
if ((Test-KanaPathInside $projectPython $sourceRoot) -or -not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
    throw 'Use an external Python executable. Run bootstrap_windows.ps1 or specify -Python.'
}
if ($PersonalOverlay) {
    $IdentityFile = [IO.Path]::GetFullPath($IdentityFile)
    $ContentRoot = [IO.Path]::GetFullPath($ContentRoot).TrimEnd('\')
    foreach ($inputPath in @($IdentityFile, $ContentRoot)) {
        if ((Test-KanaPathInside $inputPath $projectRoot) -or (Test-KanaPathInside $inputPath $ToolchainRoot) -or
            (Test-KanaPathInside $ToolchainRoot $inputPath)) {
            throw 'Keep the full-build identity and content outside the app repository and toolchain.'
        }
    }
    if (-not (Test-Path -LiteralPath $IdentityFile -PathType Leaf)) { throw 'Build identity file missing.' }
    foreach ($name in @('content.sqlite3', 'teaching_content.sqlite3')) {
        if (-not (Test-Path -LiteralPath (Join-Path $ContentRoot $name) -PathType Leaf)) {
            throw "Missing full-build resource: $name"
        }
    }
}
$identityArgs = @()
if ($PersonalOverlay) { $identityArgs = @('--identity-file', $IdentityFile) }
$appSource = Join-Path $projectRoot 'app'
$appBuild = Join-Path $ToolchainRoot 'app'
$identityTool = Join-Path $projectRoot 'tools\app_build_identity.py'
$environmentTool = Join-Path $projectRoot 'tools\build_environment.py'
$publicCheck = Join-Path $projectRoot 'tools\check_public_content.py'
$demoSource = Join-Path $projectRoot 'demo\content.json'
$demoResources = Join-Path $ToolchainRoot 'demo-resources'
$sourceResources = if ($PublicBuild) { $demoResources } else { $ContentRoot }
$sourceDatabase = Join-Path $sourceResources 'content.sqlite3'
$sdkRoot = Join-Path $ToolchainRoot 'briefcase\tools\android_sdk'
$declaredJava = Join-Path $ToolchainRoot 'briefcase\tools\java17'

function Assert-PublicContent {
    param([string]$Apk = '')
    if (-not $PublicBuild) { return }
    $arguments = @('-B', '-X', 'utf8', $publicCheck, (Split-Path -Parent $sourceDatabase), '--source', $demoSource)
    if ($Apk) { $arguments += @('--apk', $Apk) }
    & $projectPython @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Public content verification failed. Build the original demo pack in an empty resources directory.' }
}
function Set-KanaAndroidManifest {
    # Idempotent patch of the Briefcase-generated AndroidManifest.xml.
    param([Parameter(Mandatory)][xml]$Manifest)
    $androidNamespace = 'http://schemas.android.com/apk/res/android'
    [void]$Manifest.manifest.application.SetAttribute('allowBackup', $androidNamespace, 'false')
    [void]$Manifest.manifest.application.SetAttribute('fullBackupContent', $androidNamespace, 'false')
    [void]$Manifest.manifest.application.SetAttribute('dataExtractionRules', $androidNamespace, '@xml/kana_data_extraction_rules')
    $shareClass = 'org.example.kanamemory.KanaTextShareActivity'
    $shareActivity = @($Manifest.manifest.application.ChildNodes | Where-Object {
        $_.LocalName -eq 'activity' -and $_.GetAttribute('name', $androidNamespace) -eq $shareClass
    })
    if ($shareActivity.Count -eq 0) {
        $share = $Manifest.CreateElement('activity')
        [void]$share.SetAttribute('name', $androidNamespace, $shareClass)
        [void]$share.SetAttribute('exported', $androidNamespace, 'true')
        [void]$share.SetAttribute('theme', $androidNamespace, '@android:style/Theme.NoDisplay')
        [void]$share.SetAttribute('excludeFromRecents', $androidNamespace, 'true')
        [void]$share.SetAttribute('taskAffinity', $androidNamespace, '')
        $shareFilter = $Manifest.CreateElement('intent-filter')
        foreach ($shareSpec in @(@('action', 'name', 'android.intent.action.SEND'), @('category', 'name', 'android.intent.category.DEFAULT'), @('data', 'mimeType', 'text/plain'))) {
            $shareElement = $Manifest.CreateElement($shareSpec[0])
            [void]$shareElement.SetAttribute($shareSpec[1], $androidNamespace, $shareSpec[2])
            [void]$shareFilter.AppendChild($shareElement)
        }
        [void]$share.AppendChild($shareFilter)
        [void]$Manifest.manifest.application.AppendChild($share)
    }
    # boot-time overlay changes (navigation-bar mode etc.) arrive as CONFIG_ASSETS_PATHS
    # (wm_relaunch_resume_activity ... 80000000) and relaunch MainActivity; Toga rebuilds the whole
    # app on the second onCreate. Keep the template's tokens and add only assetsPaths.
    # singleTask routes later launcher/share intents to the existing instance (onNewIntent)
    # instead of stacking a new MainActivity; pyproject renders the same value on a fresh create.
    $mainClass = 'org.beeware.android.MainActivity'
    $main = @($Manifest.manifest.application.ChildNodes | Where-Object {
        $_.LocalName -eq 'activity' -and $_.GetAttribute('name', $androidNamespace) -eq $mainClass
    })
    if ($main.Count -ne 1) { throw 'Generated manifest must declare exactly one MainActivity.' }
    $tokens = [System.Collections.Generic.List[string]]::new()
    foreach ($token in ($main[0].GetAttribute('configChanges', $androidNamespace) -split '\|')) {
        if ($token -and -not $tokens.Contains($token)) { $tokens.Add($token) }
    }
    foreach ($token in @('orientation', 'screenSize', 'screenLayout', 'keyboardHidden', 'assetsPaths')) {
        if (-not $tokens.Contains($token)) { $tokens.Add($token) }
    }
    [void]$main[0].SetAttribute('configChanges', $androidNamespace, ($tokens -join '|'))
    [void]$main[0].SetAttribute('launchMode', $androidNamespace, 'singleTask')
    # Content library files (.kmlib): the ACTION_VIEW filters that app/pyproject.toml
    # (android_manifest_activity_extra_content) renders on a fresh create, word for word (tests compare
    # them); added here to a project generated before them, which `briefcase update` does not re-render.
    $libraryFilters = @'
<intent-filter>
    <action android:name="android.intent.action.VIEW" />
    <category android:name="android.intent.category.DEFAULT" />
    <category android:name="android.intent.category.BROWSABLE" />
    <data android:scheme="content" />
    <data android:scheme="file" />
    <data android:mimeType="application/vnd.kanamemory.library" />
</intent-filter>
<intent-filter>
    <action android:name="android.intent.action.VIEW" />
    <category android:name="android.intent.category.DEFAULT" />
    <category android:name="android.intent.category.BROWSABLE" />
    <data android:scheme="content" />
    <data android:scheme="file" />
    <data android:mimeType="application/octet-stream" />
</intent-filter>
<intent-filter>
    <action android:name="android.intent.action.VIEW" />
    <category android:name="android.intent.category.DEFAULT" />
    <category android:name="android.intent.category.BROWSABLE" />
    <data android:scheme="content" />
    <data android:scheme="file" />
    <data android:mimeType="*/*" />
    <data android:host="*" />
    <data android:pathSuffix=".kmlib" />
    <data android:pathPattern=".*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
</intent-filter>
<intent-filter>
    <action android:name="android.intent.action.VIEW" />
    <category android:name="android.intent.category.DEFAULT" />
    <category android:name="android.intent.category.BROWSABLE" />
    <data android:scheme="content" />
    <data android:scheme="file" />
    <data android:host="*" />
    <data android:pathSuffix=".kmlib" />
    <data android:pathPattern=".*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
    <data android:pathPattern=".*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\..*\\.kmlib" />
</intent-filter>
'@
    $viewFilters = @($main[0].ChildNodes | Where-Object {
        $_.LocalName -eq 'intent-filter' -and @($_.ChildNodes | Where-Object {
            $_.LocalName -eq 'action' -and $_.GetAttribute('name', $androidNamespace) -eq 'android.intent.action.VIEW'
        }).Count -gt 0
    })
    if ($viewFilters.Count -eq 0) {
        $fragment = [xml]('<filters xmlns:android="' + $androidNamespace + '">' + $libraryFilters + '</filters>')
        foreach ($filter in @($fragment.DocumentElement.ChildNodes | Where-Object { $_.LocalName -eq 'intent-filter' })) {
            [void]$main[0].AppendChild($Manifest.ImportNode($filter, $true))
        }
    }
}

if (-not (Test-Path -LiteralPath (Join-Path $appSource 'pyproject.toml') -PathType Leaf)) {
    throw 'App pyproject.toml missing.'
}
# The same root can serve multiple stages of one profile, never both profiles.
$profileFile = Assert-SafeGeneratedPath -Path (Join-Path $ToolchainRoot '.kana-profile') -AppRoot $ToolchainRoot
if (Test-Path -LiteralPath $profileFile) {
    if ([IO.File]::ReadAllText($profileFile) -cne $buildProfile) { throw 'Use a separate toolchain for each profile.' }
} elseif (Test-Path -LiteralPath $appBuild) {
    throw 'Refusing an unmarked existing app directory. Choose a fresh toolchain.'
}
foreach ($part in @('app', 'app\src', 'app\build', 'app\dist', 'app\icons', 'app\pyproject.toml',
                    'demo-resources', 'briefcase', 'gradle', 'pip', 'android-user', 'tmp', 'home',
                    'home\AppData\Roaming', 'home\AppData\Local')) {
    [void](Assert-SafeGeneratedPath -Path (Join-Path $ToolchainRoot $part) -AppRoot $ToolchainRoot)
}
[void][IO.Directory]::CreateDirectory($ToolchainRoot)
if (-not (Test-Path -LiteralPath $profileFile)) {
    New-Item -ItemType File -Path $profileFile -Value $buildProfile -ErrorAction Stop | Out-Null
}
$workRoot = $ToolchainRoot
$tmpPath = Join-Path $workRoot 'tmp'
$homePath = Join-Path $workRoot 'home'
$localEnvironment = @{
    BRIEFCASE_HOME = Join-Path $workRoot 'briefcase'
    GRADLE_USER_HOME = Join-Path $workRoot 'gradle'
    KANA_BUILD_PYTHON = $projectPython
    PYTHONUTF8 = '1'
    PYTHONIOENCODING = 'utf-8'
    PYTHONDONTWRITEBYTECODE = '1'
    PIP_CACHE_DIR = Join-Path $workRoot 'pip'
    ANDROID_HOME = $sdkRoot
    ANDROID_SDK_ROOT = $sdkRoot
    ANDROID_USER_HOME = Join-Path $workRoot 'android-user'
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
if (Test-Path -LiteralPath (Join-Path $declaredJava 'bin\java.exe') -PathType Leaf) {
    $localEnvironment['JAVA_HOME'] = $declaredJava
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
    & $projectPython -B -X utf8 $environmentTool --host
    if ($LASTEXITCODE -ne 0) { throw 'Build environment differs from config/build_environment.json.' }
    if ($PublicBuild) {
        if (-not (Test-Path -LiteralPath $demoResources)) {
            & $projectPython -B -X utf8 (Join-Path $projectRoot 'tools\build_demo_content.py') --source $demoSource --output $demoResources
            if ($LASTEXITCODE -ne 0) { throw 'Demo content generation failed. Use a fresh demo toolchain.' }
        }
        Assert-PublicContent
    } else {
        $teachingCheck = 'import sys; sys.path.insert(0, sys.argv[1]); from kanamemory.content_pack import validate_pack; m = validate_pack(sys.argv[2]); assert m[''profile''] == ''personal'', ''Personal build requires its complete teaching pack'''
        & $projectPython -B -X utf8 -c $teachingCheck (Join-Path $appSource 'src') (Join-Path (Split-Path -Parent $sourceDatabase) 'teaching_content.sqlite3')
        if ($LASTEXITCODE -ne 0) { throw 'Personal teaching pack is missing, incomplete, or corrupt. Rebuild it before packaging.' }
    }
    $identityJson = & $projectPython -B -X utf8 $identityTool read $appSource @identityArgs
    if ($LASTEXITCODE -ne 0) { throw 'App build identity is inconsistent.' }
    $buildIdentity = $identityJson | ConvertFrom-Json
    if ($PublicBuild -and $buildIdentity.package_id -ne 'org.example.demo.kanamemory') {
        throw 'Public demo requires its separate org.example.demo.kanamemory package ID.'
    }
    $packagedName = $buildIdentity.apk_name
    $personalAudioIncluded = Get-PersonalAudioPolicy -Python $projectPython -Database $sourceDatabase -AppBuildRoot $appBuild
    if ([IO.Path]::GetFullPath($appBuild) -eq [IO.Path]::GetFullPath($appSource)) {
        throw 'Toolchain app directory must be a generated copy, not the source app directory.'
    }
    [void](Assert-SafeGeneratedPath -Path $appBuild -AppRoot $appBuild)
    [void](Remove-StaleGeneratedModules -AppBuildRoot $appBuild -SourcePackage (Join-Path $appSource 'src/kanamemory'))
    [void](Remove-StaleGeneratedResources -AppBuildRoot $appBuild -SourceResources (Split-Path -Parent $sourceDatabase))
    [void](Remove-PublicBuildPersonalAudio -AppBuildRoot $appBuild -PersonalAudioIncluded $personalAudioIncluded)
    New-Item -ItemType Directory -Force -Path $appBuild | Out-Null
    Copy-Item -LiteralPath (Join-Path $appSource 'pyproject.toml') -Destination $appBuild -Force
    # Only Python sources, the two tzdata license files and launcher icons are staged.
    # The content is supplied separately, including for the demo. Never copy source-tree caches.
    foreach ($part in @('src', 'icons')) {
        $origin = Join-Path $appSource $part
        $target = Join-Path $appBuild $part
        $files = Get-SafeResourceFiles -ResourceRoot $origin -Boundary $appSource
        foreach ($item in $files.GetEnumerator()) {
            $relative = $item.Key
            if ($part -eq 'src') {
                if (($relative -notmatch '^kanamemory[\\/].*\.py$' -and
                     $relative -cnotmatch '^kanamemory[\\/]licenses[\\/]tzdata[\\/]LICENSE(_APACHE)?$') -or
                    $relative -match '(^|[\\/])(__pycache__|resources)[\\/]') { continue }
            } elseif ($relative -notmatch '^kanamemory-[^\\/]+\.png$') { continue }
            $dest = Assert-SafeGeneratedPath -Path (Join-Path $target $relative) -AppRoot $appBuild
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
            Copy-Item -LiteralPath $item.Value -Destination $dest -Force
        }
    }
    if ($PersonalOverlay) {
        & $projectPython -B -X utf8 $identityTool apply $appBuild --identity-file $IdentityFile | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not apply the build identity to the build copy.' }
    }
    $buildResources = Assert-SafeGeneratedPath -Path (Join-Path $appBuild 'src\kanamemory\resources') -AppRoot $appBuild
    [void][IO.Directory]::CreateDirectory($buildResources)
    Get-ChildItem -LiteralPath $sourceResources -Force | Copy-Item -Destination $buildResources -Recurse -Force
    [void](Remove-StaleGeneratedResources -AppBuildRoot $appBuild -SourceResources $sourceResources)
    [void](Remove-StaleGeneratedModules -AppBuildRoot $appBuild -SourcePackage (Join-Path $appSource 'src/kanamemory'))
    [void](Remove-PublicBuildPersonalAudio -AppBuildRoot $appBuild -PersonalAudioIncluded $personalAudioIncluded)
    Push-Location -LiteralPath $appBuild
    try {
        $gradleFile = Join-Path $appBuild 'build\kanamemory\android\gradle\app\build.gradle'
        $nativeJava = Join-Path $appSource 'native\java'
        $nativeKotlin = Join-Path $appSource 'native\kotlin\org\example\kanamemory'
        function Assert-AndroidEnvironment {
            param([switch]$Tools)
            $arguments = @('-B', '-X', 'utf8', $environmentTool, '--android-project', (Split-Path (Split-Path $gradleFile -Parent) -Parent))
            if ($Tools) {
                $arguments += @('--sdk-root', $sdkRoot)
                $contract = Get-Content -LiteralPath (Join-Path $projectRoot 'config\build_environment.json') -Raw | ConvertFrom-Json
                $java = Get-Item -LiteralPath (Join-Path $declaredJava 'bin\java.exe') -ErrorAction Stop
                if ($java.VersionInfo.FileVersion -ne $contract.android.jdk_pe_version) {
                    throw 'JDK differs from the declared version; see config/build_environment.json.'
                }
            }
            & $projectPython @arguments
            if ($LASTEXITCODE -ne 0) { throw 'Generated Android project or tools differ from the declared environment.' }
        }
        function Copy-NativeBridge {
            [void](Assert-SafeGeneratedPath -Path $gradleFile -AppRoot $appBuild)
            & $projectPython -B -X utf8 $identityTool sync-gradle $appSource --gradle $gradleFile @identityArgs | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'Could not synchronize generated Android version.' }
            $targetJava = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (
                Join-Path $appBuild 'build\kanamemory\android\gradle\app\src\main\java')
            if ((Test-Path -LiteralPath $nativeJava) -and (Test-Path -LiteralPath $targetJava)) {
                [void](Get-SafeResourceFiles -ResourceRoot (Join-Path $targetJava 'org\example\kanamemory') -Boundary $appBuild)
                Copy-Item -LiteralPath (Join-Path $nativeJava 'org') -Destination $targetJava -Recurse -Force
            }
            # AGP 9 compiles src/main/kotlin with built-in Kotlin support.
            $targetKotlin = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (
                Join-Path (Split-Path $gradleFile -Parent) 'src\main\kotlin\org\example\kanamemory')
            $kotlinSources = @(Get-ChildItem -LiteralPath $nativeKotlin -Filter '*.kt' -File)
            New-Item -ItemType Directory -Force -Path $targetKotlin | Out-Null
            foreach ($stale in @(Get-ChildItem -LiteralPath $targetKotlin -Filter '*.kt' -File)) {
                [void](Assert-SafeGeneratedPath -Path $stale.FullName -AppRoot $appBuild)
                if ($stale.Name -notin $kotlinSources.Name) {
                    Remove-Item -LiteralPath $stale.FullName -ErrorAction Stop
                }
            }
            foreach ($source in $kotlinSources) {
                Copy-Item -LiteralPath $source.FullName -Destination $targetKotlin -Force
            }
            $targetRes = Join-Path $appBuild 'build\kanamemory\android\gradle\app\src\main\res'
            [void](Get-SafeResourceFiles -ResourceRoot (Join-Path $targetRes 'xml') -Boundary $appBuild)
            Copy-Item -LiteralPath (Join-Path $appSource 'native\res\xml') -Destination $targetRes -Recurse -Force
            $manifestFile = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (
                Join-Path $appBuild 'build\kanamemory\android\gradle\app\src\main\AndroidManifest.xml')
            [xml]$manifest = Get-Content -LiteralPath $manifestFile -Raw -Encoding UTF8
            Set-KanaAndroidManifest -Manifest $manifest
            $manifest.Save($manifestFile)
        }
        function Set-KanaQuestionInventory {
            $main = Join-Path (Split-Path $gradleFile -Parent) 'src/main'
            $assets = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (Join-Path $main 'assets/kanamemory')
            if (-not $PersonalOverlay) {
                if (Test-Path -LiteralPath $assets) { throw 'Use a clean demo build directory without full assets.' }
                return
            }
            # Work only on the generated full build. Leave the ContentRoot, demo and library untouched.
            $generator = Join-Path $projectRoot 'tools/build_question_inventory.py'
            & $projectPython -I -B -X utf8 $generator $buildResources
            if ($LASTEXITCODE -ne 0) { throw 'Question inventory generation failed.' }
            $stagedResources = Join-Path $appBuild 'build/kanamemory/android/gradle/app/src/main/python/kanamemory/resources'
            foreach ($index in @('question_inventory.idx', 'route_readiness.idx', 'initial_route.idx',
                                  'reviewed_examples.idx', 'retirements.idx', 'word_sounds.idx', 'course_review.idx')) {
                [void](Assert-SafeGeneratedPath -Path (Join-Path $stagedResources $index) -AppRoot $appBuild)
                Copy-Item -LiteralPath (Join-Path $buildResources $index) -Destination $stagedResources -Force -ErrorAction Stop
            }
            # Keep large full-build databases out of Chaquopy's code archive.
            # A package-only rerun can already have both files at their final locations.
            New-Item -ItemType Directory -Force -Path $assets -ErrorAction Stop | Out-Null
            $hashes = [ordered]@{}
            foreach ($name in @('teaching_content.sqlite3', 'sentence_annotations.sqlite3')) {
                $from = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (Join-Path $stagedResources $name)
                $to = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (Join-Path $assets $name)
                $source = Join-Path $buildResources $name
                if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
                    if (Test-Path -LiteralPath $to) { throw "Stale Android database asset: $name" }
                    continue
                }
                $digest = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant()
                $current = if (Test-Path -LiteralPath $from -PathType Leaf) { $from } else { $to }
                if ((Get-FileHash -LiteralPath $current -Algorithm SHA256 -ErrorAction Stop).Hash -ne $digest) {
                    throw "Stale generated database: $name. Run build before package."
                }
                if ($current -eq $from) {
                    Move-Item -LiteralPath $from -Destination $to -Force -ErrorAction Stop
                }
                $hashes[$name] = $digest
            }
            $manifest = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (Join-Path $assets 'index.json')
            [IO.File]::WriteAllText($manifest, ($hashes | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
            $manifestFile = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (Join-Path $main 'AndroidManifest.xml')
            [xml]$document = Get-Content -LiteralPath $manifestFile -Raw -Encoding UTF8
            $ns = 'http://schemas.android.com/apk/res/android'
            $appClass = 'org.example.kanamemory.KanaApplication'
            if ($document.manifest.application.GetAttribute('name', $ns) -notin @('', $appClass)) {
                throw 'The Android template already defines a different Application class.'
            }
            [void]$document.manifest.application.SetAttribute('name', $ns, $appClass)
            $document.Save($manifestFile)
        }
        switch ($Stage) {
            'desktop' { & $projectPython -B -X utf8 -m briefcase dev --no-input }
            'create' {
                # Briefcase 0.4.5 takes template_branch only as a branch name, so the pinned commit is rolled out
                # from its template cache into a directory and given to it as a local template (build_environment.py checks the commit).
                $templateCache = Join-Path $ToolchainRoot 'briefcase\templates\briefcase-android-gradle-template'
                $pinnedTemplate = Join-Path $ToolchainRoot 'briefcase\pinned-template\briefcase-android-gradle-template'
                if ($pinnedTemplate.Contains("'")) { throw 'The toolchain path must not contain a single quote.' }
                & $projectPython -B -X utf8 $environmentTool --pinned-template $pinnedTemplate --template-cache $templateCache
                if ($LASTEXITCODE -ne 0) { throw 'The pinned Android template could not be prepared.' }
                & $projectPython -B -X utf8 -m briefcase create android --no-input --log -C "template='$pinnedTemplate'"
                if ($LASTEXITCODE -ne 0) { throw 'Briefcase create failed.' }
                [void](Remove-StaleGeneratedModules -AppBuildRoot $appBuild -SourcePackage (Join-Path $appSource 'src/kanamemory'))
                [void](Remove-StaleGeneratedResources -AppBuildRoot $appBuild -SourceResources $sourceResources)
                [void](Remove-PublicBuildPersonalAudio -AppBuildRoot $appBuild -PersonalAudioIncluded $personalAudioIncluded)
                Copy-NativeBridge
                Assert-AndroidEnvironment
            }
            { $_ -in @('build', 'gradle-inputs') } {
                if (-not (Test-Path -LiteralPath $gradleFile)) { throw 'Run create first.' }
                # Refresh Python sources/dependencies and the icon files in an existing generated project.
                & $projectPython -B -X utf8 -m briefcase update android -r --update-resources --no-input --log
                if ($LASTEXITCODE -ne 0) { throw 'Briefcase update failed.' }
                [void](Remove-StaleGeneratedModules -AppBuildRoot $appBuild -SourcePackage (Join-Path $appSource 'src/kanamemory'))
                [void](Remove-StaleGeneratedResources -AppBuildRoot $appBuild -SourceResources $sourceResources)
                [void](Remove-PublicBuildPersonalAudio -AppBuildRoot $appBuild -PersonalAudioIncluded $personalAudioIncluded)
                Copy-NativeBridge
                Assert-AndroidEnvironment -Tools
                Set-KanaQuestionInventory
                if ($Stage -eq 'build') {
                    & $projectPython -B -X utf8 -m briefcase build android --no-input --log
                }
            }
            'package' {
                Assert-AndroidEnvironment -Tools
                Set-KanaQuestionInventory
                # Gradle can append a changed app.imy after the previous one's full slot.
                # Keep incremental tasks and regenerate just the final debug archive.
                $generatedApk = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (
                    Join-Path $appBuild 'build/kanamemory/android/gradle/app/build/outputs/apk/debug/app-debug.apk')
                if (Test-Path -LiteralPath $generatedApk -PathType Leaf) {
                    Remove-Item -LiteralPath $generatedApk -ErrorAction Stop
                }
                $apk = Assert-SafeGeneratedPath -Path (Join-Path (Join-Path $appBuild 'dist') $packagedName) -AppRoot $appBuild
                & $projectPython -B -X utf8 -m briefcase package android -p debug-apk --no-input --log
                if ($LASTEXITCODE -ne 0) { throw 'Briefcase packaging failed.' }
                [void](Assert-SafeGeneratedPath -Path $apk -AppRoot $appBuild)
                if (-not (Test-Path -LiteralPath $apk -PathType Leaf)) { throw "Current-version packaged APK missing: $packagedName" }
                Assert-PackagedBuildIdentity -Python $projectPython -Apk $apk -AppSource $appSource -IdentityTool $identityTool -SdkRoot $sdkRoot
                Assert-PackagedAudioPolicy -Python $projectPython -Apk $apk -SourceDatabase $sourceDatabase -PersonalAudioIncluded $personalAudioIncluded
                & $projectPython -I -B -X utf8 (Join-Path $projectRoot 'tools/release_checks.py') $apk
                if ($LASTEXITCODE -ne 0) { throw 'APK layout check failed.' }
                Assert-PublicContent -Apk $apk
            }
        }
        if ($LASTEXITCODE -ne 0) { throw "Stage $Stage failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }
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
