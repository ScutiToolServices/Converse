@echo off
REM Opens a shell with this project's .venv already activated.
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\activate.bat" (
    echo .venv missing. Run: uv sync --python 3.12 --extra service --extra builtin
    pause
    exit /b 1
)
cmd /d /k .venv\Scripts\activate.bat