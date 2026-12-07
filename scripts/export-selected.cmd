@echo off
setlocal
rem Sycm selected-data exporter. The exporter is an adapter and does not modify sycm-cli core.
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
for %%I in ("%~dp0..") do set "PROJECT_DIR=%%~fI"
where py >nul 2>nul
if %errorlevel% equ 0 (
  py -3 "%PROJECT_DIR%\tools\export_selected.py" %*
  exit /b %errorlevel%
)
where python >nul 2>nul
if %errorlevel% equ 0 (
  python "%PROJECT_DIR%\tools\export_selected.py" %*
  exit /b %errorlevel%
)
echo Python 3 was not found. Install Python 3.10+ and retry.
exit /b 1
