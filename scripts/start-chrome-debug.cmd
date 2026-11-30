@echo off
setlocal enabledelayedexpansion

set "PORT=9222"
set "PROFILE=%LOCALAPPDATA%\chrome-debug"
set "CHROME="

for %%P in (
  "%ProgramFiles%\Google\Chrome\Application\chrome.exe"
  "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
  "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
) do if not defined CHROME if exist "%%~P" set "CHROME=%%~P"

if not defined CHROME (
  echo [ERR] chrome.exe not found. Install Google Chrome or set CHROME env var.
  if not "%1"=="--no-pause" pause
  exit /b 1
)

curl -s -m 2 --noproxy "*" http://127.0.0.1:%PORT%/json/version >nul 2>&1
if not errorlevel 1 (
  echo [OK] CDP is already listening: http://127.0.0.1:%PORT%
  exit /b 0
)

echo Starting Chrome with remote debugging on port %PORT% ...
start "" "%CHROME%" --remote-debugging-port=%PORT% --user-data-dir="%PROFILE%" --no-first-run --no-default-browser-check about:blank

for /l %%I in (1,1,15) do (
  curl -s -m 2 --noproxy "*" http://127.0.0.1:%PORT%/json/version >nul 2>&1
  if not errorlevel 1 (
    echo [OK] CDP ready: http://127.0.0.1:%PORT%
    echo      Keep this Chrome window open while the agent works.
    exit /b 0
  )
  ping -n 2 127.0.0.1 >nul
)

echo [ERR] Chrome did not open CDP on port %PORT%.
echo       If Chrome was already running with this profile, close it and retry.
if not "%1"=="--no-pause" pause
exit /b 1
