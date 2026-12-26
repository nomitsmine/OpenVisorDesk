@echo off
rem Runs from source. With no options it opens the control window.
rem With options it runs in this window, for example: "OpenVisorDesk.bat" --check
setlocal
set "HERE=%~dp0"
set "PY=%HERE%dist\OpenVisorDesk\runtime\python.exe"
if exist "%PY%" goto found
for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
if exist "%PY%" goto found
for /f "delims=" %%P in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
if exist "%PY%" goto found
echo Python 3.10 or newer was not found. Get it from https://www.python.org/downloads/
pause
exit /b 1
:found
if not "%~1"=="" goto console
for %%P in ("%PY%") do start "" "%%~dpPpythonw.exe" -B "%HERE%ui.py"
exit /b 0
:console
"%PY%" -B "%HERE%main.py" %*
echo.
pause
