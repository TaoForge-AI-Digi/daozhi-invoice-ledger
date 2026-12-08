@echo off
REM =====================================================================
REM  DAOZHI Invoice Ledger - one-click launcher
REM  Starts: local OCR engine, Jev judge, backend API, frontend UI.
REM  Services already listening on their port are skipped, so double
REM  clicking twice will not create duplicates.
REM =====================================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"
title Daozhi Invoice Ledger - Launcher

echo ============================================================
echo    DAOZHI Invoice Ledger    one-click launcher
echo ============================================================
echo.

set "ROOT=%~dp0"
for %%I in ("%ROOT%..") do set "WORKSPACE=%%~fI"

REM ---------- ports (override with environment variables) ----------
if "%BACKEND_PORT%"==""   set "BACKEND_PORT=18080"
if "%FRONTEND_PORT%"==""  set "FRONTEND_PORT=15173"
if "%OCR1_PORT%"==""      set "OCR1_PORT=18499"
if "%JEV_LLAMA_PORT%"=="" set "JEV_LLAMA_PORT=18498"

REM ---------- prerequisites --------------------------------------
set "PYTHON_BIN="
if exist "%WORKSPACE%\.venv\Scripts\python.exe" set "PYTHON_BIN=%WORKSPACE%\.venv\Scripts\python.exe"
if not defined PYTHON_BIN if exist "%ROOT%.venv\Scripts\python.exe" set "PYTHON_BIN=%ROOT%.venv\Scripts\python.exe"
if not defined PYTHON_BIN (
  where python >nul 2>&1
  if not errorlevel 1 set "PYTHON_BIN=python"
)
if not defined PYTHON_BIN (
  echo [x] Python virtual env not found. Run first:
  echo       python -m venv .venv
  echo       .venv\Scripts\pip install -r backend\requirements.txt
  echo.
  pause
  exit /b 1
)
echo [ok] Python     : %PYTHON_BIN%

if not exist "%ROOT%frontend\node_modules" (
  echo [x] Frontend dependencies missing. Run first:
  echo       cd frontend ^&^& npm install
  echo.
  pause
  exit /b 1
)
where npm >nul 2>&1
if errorlevel 1 (
  echo [x] npm not found. Install Node.js 18+ first.
  pause
  exit /b 1
)
echo [ok] Frontend   : node_modules present

REM ---------- llama-server + local weights ------------------------
set "LLAMA_BIN="
for /d %%D in ("%WORKSPACE%\llama-b13044-bin-win-*") do if exist "%%D\llama-server.exe" set "LLAMA_BIN=%%D\llama-server.exe"
if not defined LLAMA_BIN for /d %%D in ("%WORKSPACE%\llama-b11901-bin-win-*") do if exist "%%D\llama-server.exe" set "LLAMA_BIN=%%D\llama-server.exe"
if not defined LLAMA_BIN (
  where llama-server >nul 2>&1
  if not errorlevel 1 set "LLAMA_BIN=llama-server"
)
if defined LLAMA_BIN echo [ok] llama-server: !LLAMA_BIN!

set "OCR_MODEL_OK=1"
if not exist "%WORKSPACE%\models\minicpm-ocr-1.0-gguf\MiniCPM-OCR-1_0-Q8_0.gguf" set "OCR_MODEL_OK=0"
if not exist "%WORKSPACE%\models\minicpm-ocr-1.0-gguf\mmproj-model-f16-4x.gguf" set "OCR_MODEL_OK=0"

set "JEV_MODEL_OK=1"
if not exist "%WORKSPACE%\models\jev\MiniCPM-OCR-Jev-Q4_K_M.gguf" set "JEV_MODEL_OK=0"
if not exist "%WORKSPACE%\models\jev\mmproj-model-f16.gguf" set "JEV_MODEL_OK=0"

echo.
echo ---------------------- starting services ----------------------
echo.

REM ---------- 1. local OCR 1.0 (slowest to load, start first) -----
set "OCR_STATE=-"
set "OCR_MODE=go"
if not defined LLAMA_BIN set "OCR_MODE=nollama"
if "%OCR_MODEL_OK%"=="0" set "OCR_MODE=nolweights"
if "!OCR_MODE!"=="go" (
  call :portbusy %OCR1_PORT%
  if not errorlevel 1 (set "OCR_MODE=launch") else (set "OCR_MODE=running")
)
if "!OCR_MODE!"=="launch" (
  start "dz-ocr :%OCR1_PORT%" cmd /k call "%ROOT%scripts\run-ocr.bat"
  set "OCR_STATE=starting"
)
if "!OCR_MODE!"=="running"  set "OCR_STATE=already running"
if "!OCR_MODE!"=="nollama"  set "OCR_STATE=skipped (no llama-server)"
if "!OCR_MODE!"=="nolweights" set "OCR_STATE=skipped (weights missing)"
echo [*] OCR engine : !OCR_STATE!  (port %OCR1_PORT%)

REM ---------- 2. Jev judge ---------------------------------------
set "JEV_STATE=-"
set "JEV_MODE=go"
if not defined LLAMA_BIN set "JEV_MODE=nollama"
if "%JEV_MODEL_OK%"=="0" set "JEV_MODE=nolweights"
if "!JEV_MODE!"=="go" (
  call :portbusy %JEV_LLAMA_PORT%
  if not errorlevel 1 (set "JEV_MODE=launch") else (set "JEV_MODE=running")
)
if "!JEV_MODE!"=="launch" (
  start "dz-jev :%JEV_LLAMA_PORT%" cmd /k call "%ROOT%scripts\run-jev.bat"
  set "JEV_STATE=starting"
)
if "!JEV_MODE!"=="running"  set "JEV_STATE=already running"
if "!JEV_MODE!"=="nollama"  set "JEV_STATE=skipped (no llama-server)"
if "!JEV_MODE!"=="nolweights" set "JEV_STATE=skipped (weights missing)"
echo [*] Jev judge  : !JEV_STATE!  (port %JEV_LLAMA_PORT%)

REM ---------- 3. backend API -------------------------------------
call :portbusy %BACKEND_PORT%
if not errorlevel 1 (
  start "dz-backend :%BACKEND_PORT%" cmd /k call "%ROOT%scripts\run-backend.bat"
  set "BACKEND_STATE=starting"
) else (
  set "BACKEND_STATE=already running"
)
echo [*] Backend API: !BACKEND_STATE!  (port %BACKEND_PORT%)

REM sleep ~2s before starting the frontend (ping avoids PATH/timeout pitfalls)
"%SystemRoot%\System32\ping.exe" -n 3 127.0.0.1 >nul 2>&1

REM ---------- 4. frontend UI -------------------------------------
call :portbusy %FRONTEND_PORT%
if not errorlevel 1 (
  start "dz-frontend :%FRONTEND_PORT%" cmd /k call "%ROOT%scripts\run-frontend.bat"
  set "FRONTEND_STATE=starting"
  set "FRONTEND_STARTED=1"
) else (
  set "FRONTEND_STATE=already running"
  set "FRONTEND_STARTED=0"
)
echo [*] Frontend   : !FRONTEND_STATE!  (port %FRONTEND_PORT%)

echo.
echo ============================================================
echo   Ledger UI    http://127.0.0.1:%FRONTEND_PORT%
echo   API docs     http://127.0.0.1:%BACKEND_PORT%/docs
echo   Health check http://127.0.0.1:%BACKEND_PORT%/api/health
echo ------------------------------------------------------------
echo   OCR engine   !OCR_STATE!
echo   Jev judge    !JEV_STATE!
echo   Backend API  !BACKEND_STATE!
echo   Frontend UI  !FRONTEND_STATE!
echo ============================================================
echo   Each service runs in its own window; close a window to
echo   stop that service.
echo.

REM ---------- open browser ---------------------------------------
if "!FRONTEND_STARTED!"=="1" if not "%NO_BROWSER%"=="1" (
  echo [*] Waiting for frontend, then opening browser ...
  "%SystemRoot%\System32\ping.exe" -n 8 127.0.0.1 >nul 2>&1
  start "" "http://127.0.0.1:%FRONTEND_PORT%"
)

echo Press any key to close this launcher window (services keep running).
pause >nul
exit /b 0


REM ============================================================
REM  :portbusy <port>   returns errorlevel 1 when port is LISTENING
REM ============================================================
:portbusy
netstat -ano | findstr ":%~1" | findstr "LISTENING" >nul 2>&1
if errorlevel 1 exit /b 0
exit /b 1
