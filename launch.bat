@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Bot WikiMasters - Discord

echo ============================================
echo   Bot Discord - ventes WikiMasters
echo ============================================
echo.

rem --- Python present ? ---
where python >nul 2>nul
if errorlevel 1 (
    echo [ERREUR] Python n'est pas installe ou n'est pas dans le PATH.
    echo Installe-le sur https://www.python.org/downloads/ en cochant "Add to PATH".
    pause
    exit /b 1
)

rem --- Fichier .env present ? ---
if not exist ".env" (
    if exist ".env.example" (
        copy ".env.example" ".env" >nul
        echo [INFO] Fichier .env cree a partir de .env.example.
        echo        Ouvre-le et remplis DISCORD_TOKEN, WIKIMASTERS_EMAIL
        echo        et WIKIMASTERS_PASSWORD, puis relance ce fichier.
        notepad ".env"
        pause
        exit /b 0
    ) else (
        echo [ERREUR] .env et .env.example sont absents.
        pause
        exit /b 1
    )
)

rem --- Token Discord encore sur l'exemple ? ---
findstr /C:"colle_ton_token_ici" ".env" >nul 2>nul
if not errorlevel 1 (
    echo [INFO] Le token Discord n'est pas encore renseigne dans .env.
    echo        Va sur https://discord.com/developers/applications
    echo        Application ^> onglet Bot ^> Reset Token ^> Copy,
    echo        puis colle-le apres DISCORD_TOKEN= et enregistre.
    notepad ".env"
    pause
    exit /b 0
)

rem --- Dependances installees ? ---
python -c "import discord, httpx, dotenv" >nul 2>nul
if errorlevel 1 (
    echo [INFO] Installation des dependances...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [ERREUR] Installation impossible. Verifie ta connexion Internet.
        pause
        exit /b 1
    )
)

echo [INFO] Demarrage du bot... (ferme cette fenetre pour l'arreter)
echo.
python bot.py
set CODE=%errorlevel%
echo.
echo [INFO] Le bot s'est arrete (code %CODE%).
pause
