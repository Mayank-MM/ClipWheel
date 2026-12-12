$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    $Py = Join-Path $Root ".venv\Scripts\python.exe"
    if (-not (Test-Path $Py)) {
        $Py = "python"
    }

    Write-Host "[1/4] Generating icon assets..."
    & $Py "installer\make_icon.py"
    if ($LASTEXITCODE -ne 0) { throw "Icon generation failed." }

    Write-Host "[2/4] Running unit tests..."
    & $Py -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Tests failed." }

    $CommonExcludes = @(
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.QtWebEngineWidgets",
        "--exclude-module", "PySide6.QtWebEngineQuick",
        "--exclude-module", "PySide6.QtWebChannel",
        "--exclude-module", "PySide6.QtPdf",
        "--exclude-module", "PySide6.QtPdfWidgets",
        "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.QtQuickWidgets",
        "--exclude-module", "PySide6.QtQml",
        "--exclude-module", "PySide6.Qt3DCore",
        "--exclude-module", "PySide6.Qt3DRender",
        "--exclude-module", "PySide6.QtCharts",
        "--exclude-module", "PySide6.QtDataVisualization",
        "--exclude-module", "PySide6.QtSensors",
        "--exclude-module", "PySide6.QtSerialPort",
        "--exclude-module", "PySide6.QtSql",
        "--exclude-module", "PySide6.QtOpenGL",
        "--exclude-module", "PySide6.QtOpenGLWidgets"
    )
    $InstallerOnlyExcludes = @(
        "--exclude-module", "PySide6.QtMultimedia",
        "--exclude-module", "PySide6.QtMultimediaWidgets",
        "--exclude-module", "PySide6.QtNetwork"
    )

    Write-Host "[3/4] Building dist\ClipWheel.exe..."
    & $Py -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name ClipWheel `
        --icon "assets\clipwheel.ico" `
        --hidden-import PySide6.QtMultimedia `
        --hidden-import pynput.keyboard._win32 `
        --hidden-import pynput.mouse._win32 `
        --hidden-import win32timezone `
        --hidden-import win32com.client `
        @CommonExcludes `
        "main.py"
    if ($LASTEXITCODE -ne 0) { throw "Building ClipWheel.exe failed." }

    Write-Host "[4/4] Building dist\ClipWheel-Setup.exe..."
    & $Py -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name ClipWheel-Setup `
        --icon "assets\clipwheel.ico" `
        --add-data "dist\ClipWheel.exe;payload" `
        --add-data "assets\clipwheel.ico;assets" `
        --add-data "assets\clipwheel.png;assets" `
        --hidden-import win32com.client `
        @CommonExcludes `
        @InstallerOnlyExcludes `
        "installer\setup_gui.py"
    if ($LASTEXITCODE -ne 0) { throw "Building ClipWheel-Setup.exe failed." }

    Write-Host ""
    Write-Host "Build complete:"
    Get-Item "dist\ClipWheel.exe", "dist\ClipWheel-Setup.exe" | Select-Object Name, Length, FullName
}
finally {
    Pop-Location
}
