# 构建 GeminiMate Windows x64 独立桌面包（依赖 Python 3.10+、pyinstaller、pillow、pystray）
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

$PyExe = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "python" }
$InitFile = Join-Path $Root "core\__init__.py"
$InitText = Get-Content -Raw -Encoding UTF8 $InitFile
$Version = if ($InitText -match '__version__\s*=\s*"([^"]+)"') { $Matches[1] } else { "1.1.0" }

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
    $IconPy = Join-Path $WorkDir "make_icon.py"
    $IconScript = @'
import sys
from PIL import Image

im = Image.open(sys.argv[1]).convert("RGBA")
im.save(sys.argv[2], format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)])
'@
    Set-Content -Path $IconPy -Value $IconScript -Encoding UTF8
    & $PyExe $IconPy $PngPath $IcoPath
    if (Test-Path $IcoPath) {
        $IconArg = @("--icon", $IcoPath)
    }
}

$CoreDir = Join-Path $Root "core"
$UiDir = Join-Path $Root "ui"
$EntryPy = Join-Path $Root "app\win_launcher.py"

$DataArgs = @(
    "--add-data", ($CoreDir + ";core"),
    "--add-data", ($UiDir + ";ui")
)
if (Test-Path $PngPath) {
    $DataArgs += @("--add-data", ($PngPath + ";."))
}

$PyInstallerArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--windowed",
    "--name", "GeminiMate",
    "--paths", $Root,
    "--distpath", $DistDir,
    "--workpath", $WorkDir,
    "--specpath", $SpecDir
) + $DataArgs + @(
    "--hidden-import", "pystray",
    "--hidden-import", "PIL",
    "--collect-submodules", "core",
    "--collect-submodules", "ui"
) + $IconArg + @($EntryPy)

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
