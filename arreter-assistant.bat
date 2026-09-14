@echo off
setlocal
echo Arret de l'assistant juridique local...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$listener = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if ($listener) { Stop-Process -Id $listener.OwningProcess -Force; Write-Host 'Serveur assistant arrete.' -ForegroundColor Green } else { Write-Host 'Aucun serveur assistant sur le port 8000.' -ForegroundColor Yellow }"
echo Ollama n'est pas arrete.
endlocal
