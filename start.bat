@echo off
cd /d "%~dp0"
echo Installing / checking components...
python -m pip install --quiet -r requirements.txt
echo Updating the database...
python manage.py db upgrade
start "" http://127.0.0.1:8000
python run_server.py
pause
