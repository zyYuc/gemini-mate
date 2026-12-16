# 构建 GeminiMate Windows x64 独立桌面包（依赖 Python 3.10+、pyinstaller、pillow、pystray）
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

$PyExe = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "python" }
$Version = (& $PyExe -c "import re; from pathlib import Path; m = re.search(r'__version__\s*=\s*\"([^\"]+)\"', Path('core/__init__.py').read_text(encoding='utf-8')); print(m.group(1) if m else '1.1.0')").Trim()
if (-not $Version) { $Version = "1.1.0" }

$BuildBase = Join-Path $Root "build\windows"
$WorkDir = Join-Path $BuildBase "work"
$DistDir = Join-Path $BuildBase "dist"
$SpecDir = Join-Path $BuildBase "spec"
$ZipPath = Join-Path $Root ("build\GeminiMate-v" + $Version + "-Windows-x64.zip")

if (Test-Path $BuildBase) { Remove-Item -Recurse -Force $BuildBase }
New-Item -ItemType Directory -Force -Path $WorkDir, $DistDir, $SpecDir | Out-Null

$IconArg = @()
$PngPath = Join-Path $Root "app\AppIcon.png"
$IcoPath = Join-Path $WorkDir "AppIcon.ico"
if (Test-Path $PngPath) {
    & $PyExe -c "from PIL import Image; im = Image.open(r'$PngPath').convert('RGBA'); im.save(r'$IcoPath', format='ICO', sizes=[(256,256),(128,128),(64,64),(32,32),(16,16)])"
    if (Test-Path $IcoPath) {
        $IconArg = @("--icon", $IcoPath)
    }
}

$PyInstallerArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--windowed",
    "--name", "GeminiMate",
    "--distpath", $DistDir,
    "--workpath", $WorkDir,
    "--specpath", $SpecDir,
    "--add-data", "core;core",
    "--add-data", "ui;ui",
    "--add-data", "app/AppIcon.png;.",
    "--hidden-import", "pystray",
    "--hidden-import", "PIL",
    "--collect-submodules", "core",
    "--collect-submodules", "ui"
) + $IconArg + @("app/win_launcher.py")

& $PyExe @PyInstallerArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 打包失败，退出码：$LASTEXITCODE"
}

$AppFolder = Join-Path $DistDir "GeminiMate"
$ExeFile = Join-Path $AppFolder "GeminiMate.exe"
if (-not (Test-Path $ExeFile)) {
    throw "未生成预期的可执行文件：$ExeFile"
}

if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path $AppFolder -DestinationPath $ZipPath -Force

Write-Host "Windows 发布包已生成：$ZipPath"
