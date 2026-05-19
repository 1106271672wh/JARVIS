@echo off 
cd /d "C:\Users\wh\Desktop\JARVIS" 
start .venv\Scripts\python.exe -m uvicorn server:app --reload --host 127.0.0.1 --port 8000 
ping -n 8 127.0.0.1 >nul 
start http://127.0.0.1:8000
