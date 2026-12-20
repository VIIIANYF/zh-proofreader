#Requires -Version 5.1
<#
.SYNOPSIS
    构建 zhproof 桌面版（PyInstaller onedir）与每用户安装包（Inno Setup 7.1.1）。

.DESCRIPTION
    一键流程：
      1. 在 wps-addin 执行 npm.cmd run build，并把 dist 与 WPS JS RPC SDK 汇总到 build\wps-addin-stage；
      2. 生成 assets\zhproof.ico；
      3. 生成 build\version_info.txt（PyInstaller VSVersionInfo）；
      4. 用 PyInstaller 打包 dist\zhproof-desktop\zhproof-desktop.exe；
      5. 用 Inno Setup 的 ISCC.exe 编译 out\installer\zhproof-Setup-<version>.exe。

    构建环境需要：Python 3.10+（含 pyinstaller、pystray、Pillow、python-docx、pypdf、numpy、scipy、
    lxml 等运行依赖）、Node.js（wps-addin 已执行 npm install）、Inno Setup 7.1.1。
    脚本兼容 Windows PowerShell 5.1 与 PowerShell 7（pwsh），并保存为 UTF-8 带 BOM。

.PARAMETER SkipNpmBuild
    跳过 npm.cmd run build，直接使用已有的 wps-addin\dist。

.PARAMETER SkipInno
    只生成 PyInstaller onedir 目录，不编译 Inno Setup 安装包。

.PARAMETER Release
    编译完成后，将安装包归档复制到 releases\ 目录并更新 releases\SHA256SUMS.txt。

.PARAMETER PythonExe
    用于构建的 Python 可执行文件（默认 python）。

.PARAMETER Version
    覆盖版本号；默认读取 zhproof\__init__.py 的 __version__。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\build-installer.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\build-installer.ps1 -SkipNpmBuild -SkipInno
#>
[CmdletBinding()]
param(
    [switch]$SkipNpmBuild,
    [switch]$SkipInno,
    [switch]$Release,
    [string]$PythonExe = "python",
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot

function Invoke-NativeCommand {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][string]$Description
    )

    Write-Host "==> $Description"
    Push-Location -LiteralPath $WorkingDirectory
    try {
        & $FilePath @ArgumentList
        $exitCode = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    if ($exitCode -ne 0) {
        throw "$Description failed (exit code $exitCode): $FilePath"
    }
}

# ---------------------------------------------------------------------------
# 0. 版本号（可通过 -Version 覆盖，否则读取 zhproof\__init__.py）
# ---------------------------------------------------------------------------
if ([string]::IsNullOrWhiteSpace($Version)) {
    Write-Host "==> Reading __version__ from zhproof\__init__.py"
    Push-Location -LiteralPath $RepoRoot
    try {
        $versionOutput = & $PythonExe -X utf8 -c "import zhproof; print(zhproof.__version__)"
        $versionExitCode = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    if ($versionExitCode -ne 0) {
        throw "Failed to read __version__ using '$PythonExe' (exit code $versionExitCode)."
    }
    $Version = ([string]($versionOutput | Select-Object -Last 1)).Trim()
}

$Version = $Version.Trim()
if ([string]::IsNullOrWhiteSpace($Version)) {
    throw "Version is empty. Pass -Version <major.minor.patch> or fix zhproof\__init__.py."
}
if ($Version -notmatch '^[0-9A-Za-z][0-9A-Za-z._+-]*$') {
    throw "Invalid version '$Version'. Allowed characters: letters, digits, '.', '_', '+', '-' (e.g. 0.5.1)."
}

$versionMatch = [regex]::Match($Version, '^(\d+)\.(\d+)\.(\d+)')
if (-not $versionMatch.Success) {
    throw "Cannot parse '$Version' into major.minor.patch for version_info.txt (expected e.g. 0.5.1)."
}
$vMajor = [int]$versionMatch.Groups[1].Value
$vMinor = [int]$versionMatch.Groups[2].Value
$vPatch = [int]$versionMatch.Groups[3].Value
$vBuild = 0
foreach ($part in @($vMajor, $vMinor, $vPatch, $vBuild)) {
    if ($part -gt 65535) {
        throw "Version '$Version' has a component larger than 65535 and cannot be stored in a Windows file version resource."
    }
}

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
$AddinDir = Join-Path $RepoRoot "wps-addin"
$AddinDist = Join-Path $AddinDir "dist"
$BuildDir = Join-Path $RepoRoot "build"
$StageDir = Join-Path $BuildDir "wps-addin-stage"
$SdkSource = Join-Path $AddinDir "node_modules\wpsjs-rpc-sdk-new\wpsjsrpcsdk.js"
$IconPath = Join-Path $RepoRoot "assets\zhproof.ico"
$VersionInfoPath = Join-Path $BuildDir "version_info.txt"
$DesktopExe = Join-Path $RepoRoot "dist\zhproof-desktop\zhproof-desktop.exe"

Write-Host "zhproof desktop installer build — version $Version"
Write-Host "Repository root: $RepoRoot"

# ---------------------------------------------------------------------------
# 1. 构建 WPS 加载项并 stage
# ---------------------------------------------------------------------------
if (-not $SkipNpmBuild) {
    if (-not (Test-Path -LiteralPath (Join-Path $AddinDir "package.json") -PathType Leaf)) {
        throw "wps-addin not found: $AddinDir"
    }
    Invoke-NativeCommand -FilePath "npm.cmd" -ArgumentList @("run", "build") -WorkingDirectory $AddinDir -Description "[1/5] Building WPS add-in (npm.cmd run build)"
}

if (-not (Test-Path -LiteralPath $AddinDist -PathType Container)) {
    throw "Missing wps-addin\dist. Run 'npm.cmd install' and 'npm.cmd run build' in wps-addin first, or run without -SkipNpmBuild."
}

Write-Host "==> [1/5] Staging WPS add-in into build\wps-addin-stage"
if (Test-Path -LiteralPath $StageDir) {
    Remove-Item -LiteralPath $StageDir -Recurse -Force
}
New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
Copy-Item -Path (Join-Path $AddinDist "*") -Destination $StageDir -Recurse -Force

if (-not (Test-Path -LiteralPath $SdkSource -PathType Leaf)) {
    throw "Missing WPS JS RPC SDK: $SdkSource. Run 'npm.cmd install' in wps-addin first."
}
$sdkDestinationDir = Join-Path $StageDir ".debugTemp"
New-Item -ItemType Directory -Path $sdkDestinationDir -Force | Out-Null
Copy-Item -LiteralPath $SdkSource -Destination (Join-Path $sdkDestinationDir "wpsjsrpcsdk.js") -Force

# ---------------------------------------------------------------------------
# 2. 生成应用图标
# ---------------------------------------------------------------------------
Invoke-NativeCommand -FilePath $PythonExe -ArgumentList @("-X", "utf8", "packaging\generate_icon.py", "--output", "assets\zhproof.ico") -WorkingDirectory $RepoRoot -Description "[2/5] Generating assets\zhproof.ico"
if (-not (Test-Path -LiteralPath $IconPath -PathType Leaf)) {
    throw "Icon generation did not produce: $IconPath"
}

# ---------------------------------------------------------------------------
# 3. 生成 PyInstaller 版本资源 build\version_info.txt（UTF-8 无 BOM）
# ---------------------------------------------------------------------------
Write-Host "==> [3/5] Writing build\version_info.txt"
New-Item -ItemType Directory -Path $BuildDir -Force | Out-Null
$versionInfoText = @"
# UTF-8
# Generated by packaging/build-installer.ps1 for version $Version. Do not edit by hand.
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($vMajor, $vMinor, $vPatch, $vBuild),
    prodvers=($vMajor, $vMinor, $vPatch, $vBuild),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        u'080404B0',
        [StringStruct(u'CompanyName', u'zhproof'),
         StringStruct(u'FileDescription', u'zhproof 中文校对助手'),
         StringStruct(u'FileVersion', u'$Version'),
         StringStruct(u'InternalName', u'zhproof-desktop'),
         StringStruct(u'LegalCopyright', u'Copyright (c) zhproof'),
         StringStruct(u'OriginalFilename', u'zhproof-desktop.exe'),
         StringStruct(u'ProductName', u'zhproof'),
         StringStruct(u'ProductVersion', u'$Version')])
    ]),
    VarFileInfo([VarStruct(u'Translation', [2052, 1200])])
  ]
)
"@
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($VersionInfoPath, $versionInfoText, $utf8NoBom)

# ---------------------------------------------------------------------------
# 4. PyInstaller onedir
# ---------------------------------------------------------------------------
Invoke-NativeCommand -FilePath $PythonExe -ArgumentList @("-X", "utf8", "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", "dist", "--workpath", "build\pyinstaller", "packaging\zhproof.spec") -WorkingDirectory $RepoRoot -Description "[4/5] Building zhproof-desktop with PyInstaller (onedir)"
if (-not (Test-Path -LiteralPath $DesktopExe -PathType Leaf)) {
    throw "PyInstaller finished but the executable was not found: $DesktopExe"
}

# ---------------------------------------------------------------------------
# 5. Inno Setup 安装包
# ---------------------------------------------------------------------------
if ($SkipInno) {
    Write-Host ""
    Write-Host "SkipInno specified: no installer was compiled."
    Write-Host "Desktop bundle: $(Split-Path -Parent $DesktopExe)"
    exit 0
}

Write-Host "==> [5/5] Locating ISCC.exe (Inno Setup)"
$IsccPath = $null
$isccCommand = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
if ($null -ne $isccCommand) {
    $IsccPath = $isccCommand.Path
    if ([string]::IsNullOrWhiteSpace($IsccPath)) {
        $IsccPath = $isccCommand.Source
    }
}

if ([string]::IsNullOrWhiteSpace($IsccPath)) {
    $candidates = @()
    if ($env:LOCALAPPDATA) {
        $candidates += (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 7\ISCC.exe")
    }
    if (${env:ProgramFiles(x86)}) {
        $candidates += (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 7\ISCC.exe")
    }
    if ($env:ProgramFiles) {
        $candidates += (Join-Path $env:ProgramFiles "Inno Setup 7\ISCC.exe")
    }
    if ($env:LOCALAPPDATA) {
        $candidates += (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    }
    if (${env:ProgramFiles(x86)}) {
        $candidates += (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe")
    }
    if ($env:ProgramFiles) {
        $candidates += (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $IsccPath = $candidate
            break
        }
    }
}

if ([string]::IsNullOrWhiteSpace($IsccPath)) {
    throw ("ISCC.exe (Inno Setup) was not found. Install Inno Setup 7.1.1 from https://jrsoftware.org/isdl.php " +
           "and run this script again (the default per-user install is %LOCALAPPDATA%\Programs\Inno Setup 7), " +
           "or add its folder to PATH. Use -SkipInno to only build dist\zhproof-desktop.")
}

Write-Host "Using ISCC: $IsccPath"
Invoke-NativeCommand -FilePath $IsccPath -ArgumentList @("/DAppVersion=$Version", (Join-Path $RepoRoot "packaging\zhproof.iss")) -WorkingDirectory $RepoRoot -Description "[5/5] Compiling installer with Inno Setup"

$InstallerPath = Join-Path $RepoRoot "out\installer\zhproof-Setup-$Version.exe"
if (-not (Test-Path -LiteralPath $InstallerPath -PathType Leaf)) {
    throw "ISCC finished but the installer was not found: $InstallerPath"
}
$installerFile = Get-Item -LiteralPath $InstallerPath
$sizeMB = [Math]::Round($installerFile.Length / 1MB, 2)
$sha256 = (Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256).Hash

Write-Host ""
Write-Host "Installer built successfully:"
Write-Host ("  Installer: {0}" -f $InstallerPath)
Write-Host ("  Size:      {0} MB" -f $sizeMB)
Write-Host ("  SHA256:    {0}" -f $sha256)
Write-Host ("  Desktop:   {0}" -f $DesktopExe)

if ($Release) {
    $ReleasesDir = Join-Path $RepoRoot "releases"
    New-Item -ItemType Directory -Path $ReleasesDir -Force | Out-Null
    $ReleaseDest = Join-Path $ReleasesDir (Split-Path -Leaf $InstallerPath)
    Copy-Item -LiteralPath $InstallerPath -Destination $ReleaseDest -Force
    $sumsPath = Join-Path $ReleasesDir "SHA256SUMS.txt"
    $sumLines = @(
        Get-ChildItem -LiteralPath $ReleasesDir -Filter "*.exe" -File |
            Sort-Object -Property Name |
            ForEach-Object {
                $h = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
                "{0}  {1}" -f $h, $_.Name
            }
    )
    $utf8NoBomSums = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($sumsPath, (($sumLines -join "`n") + "`n"), $utf8NoBomSums)
    Write-Host ""
    Write-Host ("Archived to releases/: {0}" -f $ReleaseDest)
    Write-Host ("Updated checksums:     {0}" -f $sumsPath)
}
