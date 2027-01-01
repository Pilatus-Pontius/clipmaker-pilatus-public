@echo off
rem ClipMaker Studio launcher. Prefer a known working interpreter.
rem ASCII only for cmd.exe compatibility. No Python aliases assumed usable.
setlocal
chcp 65001 >nul
title ClipMaker Studio
cd /d "%~dp0"
set "PY="
call :try_python "%CLIPMAKER_PYTHON%"
call :try_python "%~dp0.venv\Scripts\python.exe"
call :try_python "C:\Python314\python.exe"
call :try_python "%USERPROFILE%\AppData\Local\Python\pythoncore-3.11-64\python.exe"
call :try_python "%USERPROFILE%\AppData\Local\Python\pythoncore-3.14-64\python.exe"
for /f "delims=" %%P in ('where python.exe 2^>nul') do call :try_python "%%P"
if not defined PY (
  echo No working Python 3.11+ installation was found. Repair Python and try again.
  pause
  exit /b 1
)
"%PY%" "%~dp0scripts\clip_open.py" %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
  echo.
  echo   exit code %CODE% - see the error above
  echo.
  pause
)
exit /b %CODE%

:try_python
if defined PY exit /b 0
if "%~1"=="" exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys, socket, http.server; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=%~1"
exit /b 0
