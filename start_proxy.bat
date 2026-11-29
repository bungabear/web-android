@echo off
setlocal DisableDelayedExpansion
set "proxyPython=%~dp0.venv\Scripts\python.exe"
if not exist "%proxyPython%" (
    echo Cannot find the project's Python environment. See README.md for setup. 1>&2
    exit /b 1
)
"%proxyPython%" "%~dp0proxy_server.py" --password %*
exit /b %errorlevel%
