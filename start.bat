@echo off
cd /d "%~dp0"
title Norballe - Ligue de Balle Molle

echo.
echo  NORBALLE - Ligue de Balle Molle
echo  ===================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERREUR] Python introuvable.
    echo  Installez Python depuis https://python.org
    pause
    exit /b 1
)

if not exist "venv\Scripts\python.exe" (
    echo  Creation du venv...
    python -m venv venv
)

call venv\Scripts\activate.bat

echo  Verification des dependances...
pip install -q flask werkzeug

echo  Demarrage...
python app.py

pause
