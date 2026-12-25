@echo off
cd /d "%~dp0"
python -m venv .venv || goto :error
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt || goto :error
pyinstaller --noconfirm --clean --onefile --windowed --name TextBridge --icon assets\icon.ico --add-data "assets\icon.ico;assets" main.py || goto :error
echo.
echo Built dist\TextBridge.exe
exit /b 0
:error
echo Build failed.
exit /b 1
