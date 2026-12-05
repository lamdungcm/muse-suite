@echo off
cd /d "%~dp0"

py -3.11 -V >nul 2>nul
if %errorlevel%==0 (
    py -3.11 clone_us_tabs.py %*
    goto :done
)

where py >nul 2>nul
if %errorlevel%==0 (
    py clone_us_tabs.py %*
    goto :done
)

where python >nul 2>nul
if %errorlevel%==0 (
    python clone_us_tabs.py %*
    goto :done
)

echo Khong tim thay Python (py / python) trong he thong.
pause
exit /b 1

:done
if %errorlevel% neq 0 pause
exit /b %errorlevel%
