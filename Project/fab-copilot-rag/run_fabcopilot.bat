@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] .venv\Scripts\python.exe not found. Create the virtual environment first.
    pause
    exit /b 1
)

echo [1/2] Starting FabCopilot FastAPI backend on port 8000...
start "FabCopilot FastAPI" cmd /k ".venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"

timeout /t 3 /nobreak >nul

echo [2/2] Starting FabCopilot Streamlit console...
".venv\Scripts\python.exe" -m streamlit run frontend/app.py
