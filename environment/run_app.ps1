[CmdletBinding()]
param(
    [ValidateSet('create','build','package','install','launch','desktop')]
    [string]$Stage = 'build',
    [string]$ToolchainRoot = (Join-Path $env:LOCALAPPDATA 'km'),
    [string]$Serial = 'emulator-5580',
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
if len(sys.argv) > 2 and sys.argv[2] and Path(sys.argv[2]).resolve() == database.parents[3]:
    raise SystemExit('Generated app directory resolves to the source app directory.')
with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
    row = db.execute('SELECT value FROM metadata WHERE key=?', ('audio_policy',)).fetchone()
    policy = json.loads(row[0]) if row else {}
print('true' if policy.get('personal_audio_included') is True else 'false')
'@
    $policyText = & $Python -X utf8 -c $readPolicy $Database $AppBuildRoot
    if ($LASTEXITCODE -ne 0 -or "$policyText" -notin @('true', 'false')) {
        throw 'Cannot read source content audio policy. Run tools/build_app_content.py first.'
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
            raise SystemExit('APK content database is stale; rebuild before packaging/installing.')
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
    & $Python -X utf8 -c $checkPackage $Apk $SourceDatabase $personalText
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
    & $Python -X utf8 $IdentityTool verify-apk $AppSource --apk $Apk --aapt $aapt --native-ui @identityArgs | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'APK build identity check failed; rebuild the current app version.' }
}

$ToolchainRoot = [IO.Path]::GetFullPath($ToolchainRoot)
if ($ToolchainRoot -match '[^\x00-\x7F]|\s' -or $ToolchainRoot.Length -gt 65) {
    throw 'Android ToolchainRoot must be a short ASCII path without spaces.'
}
# The system deletes old files of the temporary directory. A toolchain kept there lost sources of its generated
# project that way (2026-11-14), and Gradle then built an app without its entry classes.
$temporaryRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
if (($ToolchainRoot.TrimEnd('\') + '\').StartsWith($temporaryRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Android ToolchainRoot must not be inside the temporary directory: the system deletes old files there.'
}
$projectRoot = Split-Path -Parent $PSScriptRoot
$projectPython = if ($Python) { [IO.Path]::GetFullPath($Python) } else { Join-Path $projectRoot '.venv\Scripts\python.exe' }
if (Test-Path -LiteralPath (Join-Path $projectRoot 'clean-source-manifest.json')) { $PublicBuild = $true }
# A personal build of a clean public tree: the identity (a build identity file, tools/app_build_identity.py) and the
# content (a resources directory) are given as data from outside the tree and applied to the build copy only.
# Without both, a clean public tree builds the demo exactly as before and its demo package-ID guard stays.
$PersonalOverlay = [bool]($IdentityFile -or $ContentRoot)
if ($PersonalOverlay) {
    if (-not ($IdentityFile -and $ContentRoot)) {
        throw 'A personal build of a public tree needs both -IdentityFile and -ContentRoot.'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'clean-source-manifest.json'))) {
        throw 'IdentityFile and ContentRoot are for a clean public tree; export one first (tools/export_clean_source.py <new directory>).'
    }
    if ($PSBoundParameters.ContainsKey('PublicBuild')) {
        throw 'The public demo build takes no IdentityFile or ContentRoot.'
    }
    $IdentityFile = [IO.Path]::GetFullPath($IdentityFile)
    $ContentRoot = [IO.Path]::GetFullPath($ContentRoot).TrimEnd('\')
    foreach ($outside in @($IdentityFile, $ContentRoot)) {
        if (($outside.TrimEnd('\') + '\').StartsWith($projectRoot.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw "Personal identity and content stay outside the public tree: $outside"
        }
    }
    if (-not (Test-Path -LiteralPath $IdentityFile -PathType Leaf)) { throw "Build identity file missing: $IdentityFile" }
    if (-not (Test-Path -LiteralPath (Join-Path $ContentRoot 'teaching_content.sqlite3') -PathType Leaf)) {
        throw "Content root holds no teaching pack (teaching_content.sqlite3): $ContentRoot"
    }
    $PublicBuild = $false
}
$identityArgs = if ($PersonalOverlay) { @('--identity-file', $IdentityFile) } else { @() }
$appSource = Join-Path $projectRoot 'app'
$buildDirectory = if ($PublicBuild) { 'app-public' } else { 'app' }
$appBuild = Join-Path $ToolchainRoot $buildDirectory
$identityTool = Join-Path $projectRoot 'tools\app_build_identity.py'
$environmentTool = Join-Path $projectRoot 'tools\build_environment.py'
$sourceDatabase = if ($PersonalOverlay) { Join-Path $ContentRoot 'content.sqlite3' } else { Join-Path $appSource 'src/kanamemory/resources/content.sqlite3' }
$publicCheck = Join-Path $projectRoot 'tools\check_public_content.py'
$demoSource = Join-Path $projectRoot 'demo\content.json'
function Assert-PublicContent {
    param([string]$Apk = '')
    if (-not $PublicBuild) { return }
    $arguments = @('-X', 'utf8', $publicCheck, (Split-Path -Parent $sourceDatabase), '--source', $demoSource)
    if ($Apk) { $arguments += @('--apk', $Apk) }
    & $projectPython @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Public content verification failed. Build the original demo pack in an empty resources directory.' }
}
function Set-KanaAndroidManifest {
    # Idempotent patch of the Briefcase-generated AndroidManifest.xml (tests/test_build_environment.py runs it).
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
    # G4/N5: boot-time overlay changes (navigation-bar mode etc.) arrive as CONFIG_ASSETS_PATHS
    # (wm_relaunch_resume_activity ... 80000000) and relaunch MainActivity; Toga rebuilds the whole
    # app on the second onCreate. Keep the template's tokens and add only assetsPaths.
    # G4/N6: singleTask routes later launcher/share intents to the existing instance (onNewIntent)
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
    # Content library files (.kmlib, design 08 16.8): the ACTION_VIEW filters that app/pyproject.toml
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
if (-not (Test-Path -LiteralPath $projectPython)) { throw 'Project Python missing. Run the desktop bootstrap first.' }
if (-not (Test-Path -LiteralPath (Join-Path $appSource 'pyproject.toml'))) { throw 'App pyproject.toml missing.' }
# A development tree (no clean-source-manifest.json) holds the one, demo, edition of app/pyproject.toml and builds
# no package: the personal package is built from a clean export (build_personal_app.ps1), the demo likewise
# (build_public_app.ps1). Its desktop run applies the personal identity, config/personal_identity.json (a private
# file), to the build copy: Toga derives the learner data directory from formal_name, which must not change.
# A QA project (a separate tree with the QA identity) builds as before.
$developmentIdentity = ''
if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'clean-source-manifest.json'))) {
    $treeIdentity = & $projectPython -X utf8 $identityTool read $appSource
    if ($LASTEXITCODE -ne 0) { throw 'App build identity is inconsistent.' }
    $treePackage = ($treeIdentity | ConvertFrom-Json).package_id
    if ($treePackage -ne 'org.example.qa.kanamemory') {
        $exportHint = 'Export a clean tree first (tools/export_clean_source.py <new directory>) and build there: ' +
            'environment/build_personal_app.ps1 -IdentityFile <file> -ContentRoot <dir> for the personal package, ' +
            'environment/build_public_app.ps1 for the demo.'
        if ($treePackage -ne 'org.example.demo.kanamemory') {
            throw "app/pyproject.toml must be the public edition (the demo identity); a personal identity is a build identity file. $exportHint"
        }
        if ($Stage -ne 'desktop' -or $PublicBuild) {
            throw "A development tree builds no package and no demo. $exportHint"
        }
        $developmentIdentity = Join-Path $projectRoot 'config\personal_identity.json'
        if (-not (Test-Path -LiteralPath $developmentIdentity -PathType Leaf)) {
            throw 'The desktop run of a development tree needs config/personal_identity.json: the learner data directory follows its formal_name.'
        }
        $identityArgs = @('--identity-file', $developmentIdentity)
    }
}
& $projectPython -X utf8 $environmentTool --host
if ($LASTEXITCODE -ne 0) { throw 'Build environment differs from the declared lock; see docs/build-environment.txt.' }
Assert-PublicContent
if (-not $PublicBuild) {
    $teachingCheck = 'import sys; sys.path.insert(0, sys.argv[1]); from kanamemory.content_pack import validate_pack; m = validate_pack(sys.argv[2]); assert m[''profile''] == ''personal'', ''Personal build requires its complete teaching pack'''
    & $projectPython -X utf8 -c $teachingCheck (Join-Path $appSource 'src') (Join-Path (Split-Path -Parent $sourceDatabase) 'teaching_content.sqlite3')
    if ($LASTEXITCODE -ne 0) { throw 'Personal teaching pack is missing, incomplete, or corrupt. Rebuild it before packaging.' }
}
$identityJson = & $projectPython -X utf8 $identityTool read $appSource @identityArgs
if ($LASTEXITCODE -ne 0) { throw 'App build identity is inconsistent.' }
$buildIdentity = $identityJson | ConvertFrom-Json
if ($PublicBuild -and $buildIdentity.package_id -ne 'org.example.demo.kanamemory') {
    throw 'Public demo requires its separate org.example.demo.kanamemory package ID. Use the clean source export.'
}
if ($PersonalOverlay) {
    Write-Host ('PERSONAL build of the public tree {0}: package {1}, file {2}; identity {3}; content {4}' -f
        $projectRoot, $buildIdentity.package_id, $buildIdentity.apk_name, $IdentityFile, $ContentRoot)
} elseif ($developmentIdentity) {
    Write-Host ('DEVELOPMENT desktop run of {0}: identity {1} ({2})' -f $projectRoot, $developmentIdentity, $buildIdentity.package_id)
}
$packagedName = $buildIdentity.apk_name
$sdkRoot = Join-Path $ToolchainRoot 'briefcase\tools\android_sdk'
if ($Stage -in @('install','launch') -and $Serial -notmatch '^emulator-\d+$') {
    throw 'This development script only installs/launches on explicitly selected emulators, never a phone.'
}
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
Copy-Item -LiteralPath (Join-Path $appSource 'src') -Destination $appBuild -Recurse -Force
# The launcher icon files that pyproject's icon setting names (icons/kanamemory-<variant>-<size>.png).
Copy-Item -LiteralPath (Join-Path $appSource 'icons') -Destination $appBuild -Recurse -Force
if ($developmentIdentity) {
    # The development run: the personal identity goes into the build copy only, as for a personal build.
    & $projectPython -X utf8 $identityTool apply $appBuild --identity-file $developmentIdentity | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not apply the build identity to the build copy.' }
}
if ($PersonalOverlay) {
    # The identity goes into the build copy only (as the export writes the demo identity), then the content.
    & $projectPython -X utf8 $identityTool apply $appBuild --identity-file $IdentityFile | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not apply the build identity to the build copy.' }
    $buildResources = Join-Path $appBuild 'src\kanamemory\resources'
    New-Item -ItemType Directory -Force -Path $buildResources | Out-Null
    Get-ChildItem -LiteralPath $ContentRoot -Force | Copy-Item -Destination $buildResources -Recurse -Force
    [void](Remove-StaleGeneratedResources -AppBuildRoot $appBuild -SourceResources $ContentRoot)
}
[void](Remove-StaleGeneratedModules -AppBuildRoot $appBuild -SourcePackage (Join-Path $appSource 'src/kanamemory'))
[void](Remove-PublicBuildPersonalAudio -AppBuildRoot $appBuild -PersonalAudioIncluded $personalAudioIncluded)
$oldBriefcase = $env:BRIEFCASE_HOME
$oldGradle = $env:GRADLE_USER_HOME
$oldPython = $env:KANA_BUILD_PYTHON
$oldUtf8 = $env:PYTHONUTF8
$oldIo = $env:PYTHONIOENCODING
$oldJava = $env:JAVA_HOME
$oldAndroidHome = $env:ANDROID_HOME
$oldAndroidSdkRoot = $env:ANDROID_SDK_ROOT
try {
    $env:BRIEFCASE_HOME = Join-Path $ToolchainRoot 'briefcase'
    $env:GRADLE_USER_HOME = Join-Path $ToolchainRoot 'gradle'
    $env:KANA_BUILD_PYTHON = $projectPython
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    $env:ANDROID_HOME = $sdkRoot
    $env:ANDROID_SDK_ROOT = $sdkRoot
    $declaredJava = Join-Path $ToolchainRoot 'briefcase\tools\java17'
    if (Test-Path -LiteralPath (Join-Path $declaredJava 'bin\java.exe')) { $env:JAVA_HOME = $declaredJava }
    Push-Location -LiteralPath $appBuild
    try {
        $gradleFile = Join-Path $appBuild 'build\kanamemory\android\gradle\app\build.gradle'
        $nativeJava = Join-Path $appSource 'native\java'
        $nativeKotlin = Join-Path $appSource 'native\kotlin\org\example\kanamemory'
        function Assert-AndroidEnvironment {
            param([switch]$Tools)
            $arguments = @('-X', 'utf8', $environmentTool, '--android-project', (Split-Path (Split-Path $gradleFile -Parent) -Parent))
            if ($Tools) {
                $arguments += @('--sdk-root', $sdkRoot)
                $contract = Get-Content -LiteralPath (Join-Path $projectRoot 'config\build_environment.json') -Raw | ConvertFrom-Json
                $java = Get-Item -LiteralPath (Join-Path $declaredJava 'bin\java.exe') -ErrorAction Stop
                if ($java.VersionInfo.FileVersion -ne $contract.android.jdk_pe_version) {
                    throw 'JDK differs from the declared version; see docs/build-environment.txt.'
                }
            }
            & $projectPython @arguments
            if ($LASTEXITCODE -ne 0) { throw 'Generated Android project or tools differ from the declared environment.' }
        }
        function Copy-NativeBridge {
            [void](Assert-SafeGeneratedPath -Path $gradleFile -AppRoot $appBuild)
            & $projectPython -X utf8 $identityTool sync-gradle $appSource --gradle $gradleFile @identityArgs | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'Could not synchronize generated Android version.' }
            $targetJava = Join-Path $appBuild 'build\kanamemory\android\gradle\app\src\main\java'
            if ((Test-Path -LiteralPath $nativeJava) -and (Test-Path -LiteralPath $targetJava)) {
                Copy-Item -LiteralPath (Join-Path $nativeJava 'org') -Destination $targetJava -Recurse -Force
            }
            # AGP 9 compiles src/main/kotlin with built-in Kotlin support.
            $targetKotlin = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (
                Join-Path (Split-Path $gradleFile -Parent) 'src\main\kotlin\org\example\kanamemory')
            $kotlinSources = @(Get-ChildItem -LiteralPath $nativeKotlin -Filter '*.kt' -File)
            New-Item -ItemType Directory -Force -Path $targetKotlin | Out-Null
            foreach ($stale in @(Get-ChildItem -LiteralPath $targetKotlin -Filter '*.kt' -File)) {
                if ($stale.Name -notin $kotlinSources.Name) {
                    Remove-Item -LiteralPath $stale.FullName -ErrorAction Stop
                }
            }
            foreach ($source in $kotlinSources) {
                Copy-Item -LiteralPath $source.FullName -Destination $targetKotlin -Force
            }
            $targetRes = Join-Path $appBuild 'build\kanamemory\android\gradle\app\src\main\res'
            Copy-Item -LiteralPath (Join-Path $appSource 'native\res\xml') -Destination $targetRes -Recurse -Force
            $manifestFile = Join-Path $appBuild 'build\kanamemory\android\gradle\app\src\main\AndroidManifest.xml'
            [xml]$manifest = Get-Content -LiteralPath $manifestFile -Raw -Encoding UTF8
            Set-KanaAndroidManifest -Manifest $manifest
            $manifest.Save($manifestFile)
        }
        function Install-QuestionInventory {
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
            'desktop' { & $projectPython -X utf8 -m briefcase dev --no-input }
            'create' {
                # Briefcase 0.4.5 takes template_branch only as a branch name, so the pinned commit is rolled out
                # from its template cache into a directory and given to it as a local template (see
                # docs/build-environment.txt); build_environment.py checks the commit.
                $templateCache = Join-Path $ToolchainRoot 'briefcase\templates\briefcase-android-gradle-template'
                $pinnedTemplate = Join-Path $ToolchainRoot 'briefcase\pinned-template\briefcase-android-gradle-template'
                if ($pinnedTemplate.Contains("'")) { throw 'The toolchain path must not contain a single quote.' }
                & $projectPython -X utf8 $environmentTool --pinned-template $pinnedTemplate --template-cache $templateCache
                if ($LASTEXITCODE -ne 0) { throw 'The pinned Android template could not be prepared.' }
                & $projectPython -X utf8 -m briefcase create android --no-input --log -C "template='$pinnedTemplate'"
                if ($LASTEXITCODE -ne 0) { throw 'Briefcase create failed.' }
                [void](Remove-StaleGeneratedModules -AppBuildRoot $appBuild -SourcePackage (Join-Path $appSource 'src/kanamemory'))
                [void](Remove-StaleGeneratedResources -AppBuildRoot $appBuild -SourceResources (Split-Path -Parent $sourceDatabase))
                [void](Remove-PublicBuildPersonalAudio -AppBuildRoot $appBuild -PersonalAudioIncluded $personalAudioIncluded)
                Copy-NativeBridge
                Assert-AndroidEnvironment
            }
            'build' {
                if (-not (Test-Path -LiteralPath $gradleFile)) { throw 'Run create first.' }
                # Refresh Python sources/dependencies and the icon files in an existing generated project.
                & $projectPython -X utf8 -m briefcase update android -r --update-resources --no-input --log
                if ($LASTEXITCODE -ne 0) { throw 'Briefcase update failed.' }
                [void](Remove-StaleGeneratedModules -AppBuildRoot $appBuild -SourcePackage (Join-Path $appSource 'src/kanamemory'))
                [void](Remove-StaleGeneratedResources -AppBuildRoot $appBuild -SourceResources (Split-Path -Parent $sourceDatabase))
                [void](Remove-PublicBuildPersonalAudio -AppBuildRoot $appBuild -PersonalAudioIncluded $personalAudioIncluded)
                Copy-NativeBridge
                Assert-AndroidEnvironment -Tools
                Install-QuestionInventory
                & $projectPython -X utf8 -m briefcase build android --no-input --log
            }
            'package' {
                Assert-AndroidEnvironment -Tools
                Install-QuestionInventory
                # Gradle can append a changed app.imy after the previous one's full slot.
                # Keep incremental tasks and regenerate just the final debug archive.
                $generatedApk = Assert-SafeGeneratedPath -AppRoot $appBuild -Path (
                    Join-Path $appBuild 'build/kanamemory/android/gradle/app/build/outputs/apk/debug/app-debug.apk')
                if (Test-Path -LiteralPath $generatedApk -PathType Leaf) {
                    Remove-Item -LiteralPath $generatedApk -ErrorAction Stop
                }
                & $projectPython -X utf8 -m briefcase package android -p debug-apk --no-input --log
                if ($LASTEXITCODE -ne 0) { throw 'Briefcase packaging failed.' }
                $artifacts = Join-Path $PSScriptRoot 'artifacts'
                New-Item -ItemType Directory -Force -Path $artifacts | Out-Null
                $apk = Join-Path (Join-Path $appBuild 'dist') $packagedName
                if (-not (Test-Path -LiteralPath $apk -PathType Leaf)) { throw "Current-version packaged APK missing: $packagedName" }
                Assert-PackagedBuildIdentity -Python $projectPython -Apk $apk -AppSource $appSource -IdentityTool $identityTool -SdkRoot $sdkRoot
                Assert-PackagedAudioPolicy -Python $projectPython -Apk $apk -SourceDatabase $sourceDatabase -PersonalAudioIncluded $personalAudioIncluded
                & $projectPython -I -B -X utf8 (Join-Path $projectRoot 'tools/release_checks.py') $apk
                if ($LASTEXITCODE -ne 0) { throw 'APK layout check failed.' }
                Assert-PublicContent -Apk $apk
                Copy-Item -LiteralPath $apk -Destination $artifacts -Force
            }
            'install' {
                $apk = Join-Path $appBuild 'build\kanamemory\android\gradle\app\build\outputs\apk\debug\app-debug.apk'
                # Briefcase package moves the built APK into dist.
                if (-not (Test-Path -LiteralPath $apk)) {
                    $apk = Join-Path (Join-Path $appBuild 'dist') $packagedName
                }
                if (-not (Test-Path -LiteralPath $apk)) { throw 'Build APK first.' }
                Assert-PackagedBuildIdentity -Python $projectPython -Apk $apk -AppSource $appSource -IdentityTool $identityTool -SdkRoot $sdkRoot
                Assert-PackagedAudioPolicy -Python $projectPython -Apk $apk -SourceDatabase $sourceDatabase -PersonalAudioIncluded $personalAudioIncluded
                Assert-PublicContent -Apk $apk
                & (Join-Path $ToolchainRoot 'briefcase\tools\android_sdk\platform-tools\adb.exe') -s $Serial install -r $apk
            }
            'launch' {
                $activity = $buildIdentity.package_id + '/org.beeware.android.MainActivity'
                & (Join-Path $ToolchainRoot 'briefcase\tools\android_sdk\platform-tools\adb.exe') -s $Serial shell am start -n $activity
            }
        }
        if ($LASTEXITCODE -ne 0) { throw "Stage $Stage failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }
} finally {
    $env:BRIEFCASE_HOME = $oldBriefcase
    $env:GRADLE_USER_HOME = $oldGradle
    $env:KANA_BUILD_PYTHON = $oldPython
    $env:PYTHONUTF8 = $oldUtf8
    $env:PYTHONIOENCODING = $oldIo
    $env:JAVA_HOME = $oldJava
    $env:ANDROID_HOME = $oldAndroidHome
    $env:ANDROID_SDK_ROOT = $oldAndroidSdkRoot
}
