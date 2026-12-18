@echo off
rem Trio Translate Windows launcher. Avoids a console window when pythonw exists.
setlocal
set "ROOT=%~dp0"
if exist "%ROOT%.venv\Scripts\pythonw.exe" (
    start "" "%ROOT%.venv\Scripts\pythonw.exe" "%ROOT%launch.py" %*
    exit /b 0
)
where pyw >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 "%ROOT%launch.py" %*
    exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%ROOT%launch.py" %*
    exit /b 0
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%ROOT%launch.py" %*
    exit /b %errorlevel%
)
where python >nul 2>nul
if not errorlevel 1 (
    python "%ROOT%launch.py" %*
    exit /b %errorlevel%
)
echo Trio Translate needs Python 3.11 or newer. Install Python or create .venv. 1>&2
exit /b 1
