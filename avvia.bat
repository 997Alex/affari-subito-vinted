@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Affari Subito Vinted - ricerca web locale

python --version >nul 2>&1
if errorlevel 1 (
    echo Python non trovato. Installa Python 3.10 o superiore da https://www.python.org/downloads/
    pause
    exit /b 1
)

python -c "import playwright, bs4, lxml" >nul 2>&1
if errorlevel 1 (
    echo Installazione dipendenze in corso...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Errore durante l'installazione delle dipendenze.
        pause
        exit /b 1
    )
)

python web_ui.py %*
echo.
pause
