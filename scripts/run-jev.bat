@echo off
REM =====================================================================
REM  MiniCPM-OCR-Jev local judge engine (llama.cpp, default :18498)
REM  Jev is a 2B scoring model: returns 0..1, does NOT transcribe text.
REM  Called by start.bat, can also be run standalone.
REM =====================================================================
setlocal enabledelayedexpansion

set "ROOT=%~dp0.."
for %%I in ("%ROOT%\..") do set "WORKSPACE=%%~fI"

if "%JEV_MODEL_DIR%"==""   set "JEV_MODEL_DIR=%WORKSPACE%\models\jev"
if "%JEV_GGUF_FILE%"==""   set "JEV_GGUF_FILE=MiniCPM-OCR-Jev-Q4_K_M.gguf"
if "%JEV_MMPROJ_FILE%"=="" set "JEV_MMPROJ_FILE=mmproj-model-f16.gguf"
if "%JEV_LLAMA_PORT%"==""  set "JEV_LLAMA_PORT=18498"
if "%JEV_CTX_SIZE%"==""    set "JEV_CTX_SIZE=8192"

REM --- locate llama-server (Jev requires >= b13044) ---
set "LLAMA_BIN="
if not "%LLAMA_SERVER_BIN%"=="" set "LLAMA_BIN=%LLAMA_SERVER_BIN%"
if not defined LLAMA_BIN for /d %%D in ("%WORKSPACE%\llama-b13044-bin-win-*") do if exist "%%D\llama-server.exe" set "LLAMA_BIN=%%D\llama-server.exe"
if not defined LLAMA_BIN for /d %%D in ("%WORKSPACE%\llama-b11901-bin-win-*") do if exist "%%D\llama-server.exe" set "LLAMA_BIN=%%D\llama-server.exe"
if not defined LLAMA_BIN (
  where llama-server >nul 2>&1
  if not errorlevel 1 set "LLAMA_BIN=llama-server"
)
if not defined LLAMA_BIN (
  echo [x] llama-server.exe not found - Jev needs llama.cpp b13044 or newer
  echo     Download and extract into: %WORKSPACE%
  echo     https://github.com/ggml-org/llama.cpp/releases/tag/b13044
  pause
  exit /b 1
)
echo [*] llama-server : %LLAMA_BIN%

REM --- weights check ---
if not exist "%JEV_MODEL_DIR%\%JEV_GGUF_FILE%" (
  echo [x] Missing model: %JEV_MODEL_DIR%\%JEV_GGUF_FILE%
  echo     https://huggingface.co/openbmb/MiniCPM-OCR-Jev-gguf
  pause
  exit /b 1
)
if not exist "%JEV_MODEL_DIR%\%JEV_MMPROJ_FILE%" (
  echo [x] Missing vision projector: %JEV_MODEL_DIR%\%JEV_MMPROJ_FILE%
  pause
  exit /b 1
)

REM --- GPU detection ---
set "GPU_LAYERS=0"
"%LLAMA_BIN%" --list-devices >"%TEMP%\dz_llama_devices.txt" 2>nul
findstr /i /r "vulkan cuda rocm sycl" "%TEMP%\dz_llama_devices.txt" >nul 2>&1
if not errorlevel 1 set "GPU_LAYERS=99"
if not "%JEV_GPU_LAYERS%"=="" set "GPU_LAYERS=%JEV_GPU_LAYERS%"
echo [*] GPU layers   : %GPU_LAYERS%

echo [*] model        : %JEV_MODEL_DIR%\%JEV_GGUF_FILE%
echo [*] endpoint     : http://127.0.0.1:%JEV_LLAMA_PORT%/health
echo [*] watch for "decision model type: openbmb-minicpm-ocr-jev" = loaded OK
echo.

"%LLAMA_BIN%" -m "%JEV_MODEL_DIR%\%JEV_GGUF_FILE%" --mmproj "%JEV_MODEL_DIR%\%JEV_MMPROJ_FILE%" -ngl %GPU_LAYERS% -c %JEV_CTX_SIZE% --host 127.0.0.1 --port %JEV_LLAMA_PORT%

echo.
echo [x] Jev service exited with code %errorlevel%
pause
