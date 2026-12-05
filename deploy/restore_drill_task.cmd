@echo off
cd /d "C:\Users\Y E S\OneDrive\Desktop\AI Projects\hospital_app"
set DISABLE_SQLALCHEMY_CEXT=1
echo [%date% %time%] restore_drill_task.cmd start >> "C:\HMS\logs\tasks.log"
"C:\Users\Y E S\AppData\Local\Python\pythoncore-3.15-64\python.exe" manage.py restore-drill >> "C:\HMS\logs\restore_drill.log" 2>&1

