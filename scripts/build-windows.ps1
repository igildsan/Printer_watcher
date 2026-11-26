$ErrorActionPreference = 'Stop'

Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    python -c "import platform, sys; sys.exit(0 if sys.platform == 'win32' and platform.machine() == 'AMD64' and sys.maxsize > 2**32 else 'Use x64 Windows Python to build Printer Watcher.')"
    if ($LASTEXITCODE -ne 0) { throw 'Python architecture check failed.' }

    python -m pip install -r backend/requirements-windows-build.txt
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }

    npm.cmd --prefix frontend ci
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }

    npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }

    python -m PyInstaller --noconfirm backend/printer-watcher.spec
    if ($LASTEXITCODE -ne 0) { throw 'Executable build failed.' }
}
finally {
    Pop-Location
}
