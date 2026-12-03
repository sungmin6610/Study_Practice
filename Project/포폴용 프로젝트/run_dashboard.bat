@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting UCI SECOM Anomaly Detection Dashboard...
python -m streamlit run app.py
pause
