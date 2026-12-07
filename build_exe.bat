@echo off
rem Build ShotApp.exe (first run takes a few minutes)
pip install pyinstaller PySide6 pillow jpholiday
pyinstaller --noconfirm --windowed --name ShotApp shot_app.py
echo.
echo Done: dist\ShotApp\ShotApp.exe
pause
