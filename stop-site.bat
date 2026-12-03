@echo off
rem ESCH mirror site - stop the local preview server (port 4173)
rem Chinese output is printed by tools\serve.py (Python). Do NOT put non-ASCII text in
rem this file: cmd.exe mis-parses multi-byte lines once the code page is switched, which
rem turned comments/echo lines into bogus commands.
setlocal
cd /d "%~dp0"
rem "where python" also matches Microsoft Store's fake alias, so probe the interpreter.
python -c "import sys" >nul 2>&1
if errorlevel 1 goto :nopython
python "tools\serve.py" preview-stop
exit /b %errorlevel%
:nopython
echo [escah] Python 3 is required but not available in PATH.
echo         Install Python 3, then run this file again.
timeout /t 15 /nobreak >nul 2>&1
exit /b 1
