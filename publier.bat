@echo off
echo ==========================================
echo   NORBALLE - Publication des stats
echo ==========================================
echo.

echo Generation du site statique...
venv\Scripts\python.exe freeze.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo ERREUR lors de la generation.
    pause
    exit /b 1
)

echo.
echo Publication sur GitHub...
git add docs/
git commit -m "maj stats %date%"
git push

echo.
echo ==========================================
echo   Stats publiees sur GitHub Pages !
echo ==========================================
pause
