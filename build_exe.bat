@echo off
REM Builds a single SpaceFinder.exe you can copy to any offline Windows PC (no Python needed there).
REM Run this once on a PC that has Python + internet (or pip wheels on a USB stick).
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller send2trash opencv-python-headless pillow numpy
python tools\version_info.py version_info.txt
python -m PyInstaller --noconfirm --onefile --windowed --name SpaceFinder ^
  --uac-admin --hidden-import send2trash --version-file version_info.txt main.py
echo.
echo Done: dist\SpaceFinder.exe
pause
