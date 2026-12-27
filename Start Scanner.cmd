@echo off
setlocal
cd /d "%~dp0"
set "runtime=%~dp0.runtime"
if not exist "%runtime%\pythonw.exe" goto missing
if not exist ".runtime\rtlsdr\__init__.py" goto missing
if not exist "%runtime%\python.exe" goto missing
"%runtime%\python.exe" "%~dp0launch.py" %*
if errorlevel 1 pause
exit /b
:missing
echo Extract the complete Easy-SDR-Windows ZIP before starting the scanner.
pause
