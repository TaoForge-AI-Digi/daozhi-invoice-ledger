@echo off
REM =====================================================================
REM  Frontend dev server (Vite, default :15173)
REM  Called by start.bat, can also be run standalone.
REM =====================================================================
setlocal

set "ROOT=%~dp0.."
if "%BACKEND_PORT%"=="" set "BACKEND_PORT=18080"
set "VITE_API_URL=http://127.0.0.1:%BACKEND_PORT%"

cd /d "%ROOT%\frontend"
echo [frontend] npm run dev  (API -> %VITE_API_URL%)
call npm run dev

echo.
echo [!] Frontend exited with code %errorlevel%
pause
