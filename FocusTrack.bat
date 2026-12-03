@echo off
rem Lanzador de FocusTrack Pro para Windows: crea el entorno la primera vez y abre el widget sin consola.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Preparando FocusTrack Pro por primera vez...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py"
