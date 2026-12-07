@echo off
rem Build AS_sniper.exe (first run takes a few minutes)
pip install pyinstaller PySide6 pillow jpholiday
pyinstaller --noconfirm --windowed --name AS_sniper shot_app.py
echo.
echo Done: dist\AS_sniper\AS_sniper.exe
pause
