@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist .env copy .env.example .env >nul
start "" http://127.0.0.1:5000
.venv\Scripts\python app.py
pause
