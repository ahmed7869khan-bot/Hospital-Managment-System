@echo off
rem Restart the Hospital Management System after an update. Right-click > Run as administrator.
schtasks /End /TN "HMS server"
timeout /t 3 /nobreak >nul
for /f "tokens=5" %%p in ('netstat -ano ^| findstr "127.0.0.1:8000" ^| findstr LISTENING') do taskkill /F /PID %%p >nul 2>&1
schtasks /Run /TN "HMS server"
echo HMS restarted. Open https://hms.cmc.local
