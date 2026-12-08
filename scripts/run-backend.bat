@echo off
REM =====================================================================
REM  Backend launcher (FastAPI, default :18080)
REM  Called by start.bat, can also be run standalone.
REM =====================================================================
setlocal

set "ROOT=%~dp0.."

set "PYTHON_BIN="
if exist "%ROOT%\..\.venv\Scripts\python.exe" set "PYTHON_BIN=%ROOT%\..\.venv\Scripts\python.exe"
if not defined PYTHON_BIN if exist "%ROOT%\.venv\Scripts\python.exe" set "PYTHON_BIN=%ROOT%\.venv\Scripts\python.exe"
if not defined PYTHON_BIN set "PYTHON_BIN=python"

if "%BACKEND_PORT%"=="" set "BACKEND_PORT=18080"

set "DATABASE_URL=sqlite+aiosqlite:///./invoice_dev.db"
set "DEBUG=false"
set "PYTHONPATH=%ROOT%\packages\invoice-core\src"

cd /d "%ROOT%\backend"
echo [backend] %PYTHON_BIN% uvicorn app.main:app --port %BACKEND_PORT%
"%PYTHON_BIN%" -m uvicorn app.main:app --host 127.0.0.1 --port %BACKEND_PORT%

echo.
echo [!] Backend exited with code %errorlevel%
pause
