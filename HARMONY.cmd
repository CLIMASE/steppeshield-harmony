@echo off
rem Start SteppeShield HARMONY from source (no console window). Use this when the unsigned exe is blocked by Windows.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo .venv not found. Run:  python -m venv .venv ^&^& .venv\Scripts\pip install -e .[gui,ai]
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m harmony.app
