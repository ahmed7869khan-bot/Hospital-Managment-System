@echo off
cd /d "C:\Users\Y E S\OneDrive\Desktop\AI Projects\hospital_app"
set DISABLE_SQLALCHEMY_CEXT=1
echo [%date% %time%] run_server_task.cmd start >> "C:\HMS\logs\tasks.log"
"C:\Users\Y E S\AppData\Local\Python\pythoncore-3.15-64\python.exe" run_server.py >> "C:\HMS\logs\server.log" 2>&1

