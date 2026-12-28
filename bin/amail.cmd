@echo off
rem Legacy single-line shim. For multiline/UTF-8/shell-metachar payloads use native amail.exe (pip/pipx),
rem bin\amail.ps1, or --body-file / --body-file - instead of relying on cmd.exe %* forwarding.
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "REPO_ROOT=%~dp0.."
if defined PYTHONPATH (
    set "PYTHONPATH=%REPO_ROOT%\src;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%REPO_ROOT%\src"
)

where py >nul 2>nul
if not errorlevel 1 goto use_py

for /f "delims=" %%P in ('where python 2^>nul') do (
    echo "%%P" | findstr /I /C:"\Microsoft\WindowsApps\python.exe" >nul
    if errorlevel 1 (
        "%%P" -X utf8 -S "%REPO_ROOT%\src\aim_mailbox\__main__.py" %*
        exit /b %ERRORLEVEL%
    )
)
echo [ERROR] Python 3.10+ is required on PATH. 1>&2
exit /b 1

:use_py
py -3 -X utf8 -S "%REPO_ROOT%\src\aim_mailbox\__main__.py" %*
exit /b %ERRORLEVEL%
