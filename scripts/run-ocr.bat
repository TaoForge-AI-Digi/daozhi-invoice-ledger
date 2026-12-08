@echo off
REM =====================================================================
REM  MiniCPM-OCR 1.0 local recognition engine (llama.cpp, default :18499)
REM  Called by start.bat, can also be run standalone.
REM =====================================================================
setlocal enabledelayedexpansion

set "ROOT=%~dp0.."
for %%I in ("%ROOT%\..") do set "WORKSPACE=%%~fI"

if "%OCR1_MODEL_DIR%"==""  set "OCR1_MODEL_DIR=%WORKSPACE%\models\minicpm-ocr-1.0-gguf"
if "%OCR1_GGUF_FILE%"==""  set "OCR1_GGUF_FILE=MiniCPM-OCR-1_0-Q8_0.gguf"
if "%OCR1_MMPROJ_FILE%"=="" set "OCR1_MMPROJ_FILE=mmproj-model-f16-4x.gguf"
if "%OCR1_DSPARK_FILE%"=="" set "OCR1_DSPARK_FILE=dspark-MiniCPM-OCR-1_0-Q8_0.gguf"
if "%OCR1_PORT%"==""       set "OCR1_PORT=18499"
if "%OCR1_CTX_SIZE%"==""   set "OCR1_CTX_SIZE=8192"

REM --- locate llama-server (b13044 preferred, shared with Jev) ---
set "LLAMA_BIN="
if not "%LLAMA_SERVER_BIN%"=="" set "LLAMA_BIN=%LLAMA_SERVER_BIN%"
if not defined LLAMA_BIN for /d %%D in ("%WORKSPACE%\llama-b13044-bin-win-*") do if exist "%%D\llama-server.exe" set "LLAMA_BIN=%%D\llama-server.exe"
if not defined LLAMA_BIN for /d %%D in ("%WORKSPACE%\llama-b11901-bin-win-*") do if exist "%%D\llama-server.exe" set "LLAMA_BIN=%%D\llama-server.exe"
if not defined LLAMA_BIN (
  where llama-server >nul 2>&1
  if not errorlevel 1 set "LLAMA_BIN=llama-server"
)
if not defined LLAMA_BIN (
  echo [x] llama-server.exe not found
  echo     Download b13044 and extract into: %WORKSPACE%
  echo     https://github.com/ggml-org/llama.cpp/releases/tag/b13044
  echo     Or set LLAMA_SERVER_BIN to the executable path.
  pause
  exit /b 1
)
echo [*] llama-server : %LLAMA_BIN%

REM --- weights check (no silent multi-GB download on double-click) ---
if not exist "%OCR1_MODEL_DIR%\%OCR1_GGUF_FILE%" (
  echo [x] Missing model: %OCR1_MODEL_DIR%\%OCR1_GGUF_FILE%
  echo     https://huggingface.co/openbmb/MiniCPM-OCR-1.0-gguf
  pause
  exit /b 1
)
if not exist "%OCR1_MODEL_DIR%\%OCR1_MMPROJ_FILE%" (
  echo [x] Missing vision projector: %OCR1_MODEL_DIR%\%OCR1_MMPROJ_FILE%
  pause
  exit /b 1
)

REM --- GPU detection ---
set "GPU_LAYERS=0"
"%LLAMA_BIN%" --list-devices >"%TEMP%\dz_llama_devices.txt" 2>nul
findstr /i /r "vulkan cuda rocm sycl" "%TEMP%\dz_llama_devices.txt" >nul 2>&1
if not errorlevel 1 set "GPU_LAYERS=99"
if not "%OCR1_GPU_LAYERS%"=="" set "GPU_LAYERS=%OCR1_GPU_LAYERS%"
echo [*] GPU layers   : %GPU_LAYERS%

REM --- DSpark speculative decoding (only when weights exist) ---
set "EXTRA="
if not "%OCR1_DSPARK%"=="0" if exist "%OCR1_MODEL_DIR%\%OCR1_DSPARK_FILE%" (
  set EXTRA=!EXTRA! --model-draft "%OCR1_MODEL_DIR%\%OCR1_DSPARK_FILE%" --spec-type draft-dspark --spec-draft-n-max 15
  if not "%GPU_LAYERS%"=="0" set EXTRA=!EXTRA! --gpu-layers-draft 99
  echo [*] DSpark       : enabled
) else (
  echo [*] DSpark       : disabled - standard decoding
)
if "%GPU_LAYERS%"=="0" set EXTRA=!EXTRA! --no-mmproj-offload

echo [*] model        : %OCR1_MODEL_DIR%\%OCR1_GGUF_FILE%
echo [*] endpoint     : http://127.0.0.1:%OCR1_PORT%/v1/chat/completions  (alias=minicpm-ocr)
echo.

"%LLAMA_BIN%" -m "%OCR1_MODEL_DIR%\%OCR1_GGUF_FILE%" --mmproj "%OCR1_MODEL_DIR%\%OCR1_MMPROJ_FILE%" -ngl %GPU_LAYERS% -c %OCR1_CTX_SIZE% --parallel 1 --host 127.0.0.1 --port %OCR1_PORT% --alias minicpm-ocr --jinja --reasoning off !EXTRA!

echo.
echo [x] OCR service exited with code %errorlevel%
pause
