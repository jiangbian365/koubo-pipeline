@echo off
rem ============================================================
rem  Koubo Pipeline launcher (ASCII only, no encoding issues)
rem  All checks and messages live in bootstrap.py (UTF-8).
rem ============================================================
cd /d "%~dp0"
title Koubo Pipeline

set "PY="
if exist "python\python.exe" set "PY=python\python.exe"
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY where python >nul 2>nul && set "PY=python"

if not defined PY (
  echo.
  echo [ERROR] Python not found.
  echo         Install Python 3.10+ and tick "Add Python to PATH":
  echo         https://www.python.org/downloads/windows/
  echo.
  pause
  exit /b 1
)

"%PY%" bootstrap.py %*
if errorlevel 1 (
  echo.
  pause
)
exit /b 0
