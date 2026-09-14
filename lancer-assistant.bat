@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo       Assistant juridique local - Ollama Qwen 3.8 27B
echo ============================================================
echo.
echo Le serveur sera disponible sur https://localhost
echo Utilisez Ctrl+C pour l'arreter.
echo.

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run-local.ps1" -Ollama %*
set "ASSISTANT_EXIT=%ERRORLEVEL%"

if not "%ASSISTANT_EXIT%"=="0" (
    echo.
    echo Echec du lancement. Consultez le message ci-dessus.
    pause
)

exit /b %ASSISTANT_EXIT%
