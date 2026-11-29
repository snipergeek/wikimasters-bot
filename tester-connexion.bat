@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Bot WikiMasters - test de connexion

echo ============================================
echo   Test de connexion a WikiMasters
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERREUR] Python n'est pas installe ou n'est pas dans le PATH.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [ERREUR] Fichier .env absent. Lance d'abord launch.bat.
    pause
    exit /b 1
)

python -c "import httpx, dotenv" >nul 2>nul
if errorlevel 1 (
    echo [INFO] Installation des dependances...
    python -m pip install -r requirements.txt
)

python sources.py
echo.
pause
