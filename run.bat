@echo off
rem Start i-FIT Routes (Windows). It opens in your browser by itself.
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (py -3 -m raceroutes %*) else (python -m raceroutes %*)
if errorlevel 1 pause
