@echo off
setlocal enabledelayedexpansion
title AlgoTrade Live - Real-Time Strategy Comparison Platform

echo ============================================================
echo   AlgoTrade Live Launcher
echo   One Market. Multiple Strategies. Real-Time Insights.
echo ============================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python is not installed or not in PATH.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Creating Python virtual environment...
    python -m venv .venv
    if %errorlevel% neq 0 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -c "import flask, flask_socketio, growwapi, pandas, numpy, yfinance, sqlalchemy, dotenv, pytz" >nul 2>nul
if %errorlevel% neq 0 (
    echo [INFO] Installing dependencies from requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if %errorlevel% neq 0 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
) else (
    echo [OK] Virtual environment and dependencies verified.
)

if not exist "data\sample_data.csv" (
    echo [INFO] Generating offline demonstration dataset...
    ".venv\Scripts\python.exe" scripts\generate_sample_data.py
)

echo [INFO] Starting AlgoTrade Live server on http://127.0.0.1:5000 ...
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:5000"
".venv\Scripts\python.exe" app.py
