@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import flask" 2>nul || python -m pip install flask requests
start "" http://localhost:8090
python app.py
pause
