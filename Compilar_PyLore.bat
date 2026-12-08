@echo off
rem PyLore - compila el instalador de Windows desde cero (doble clic). Borra los restos de
rem compilaciones anteriores y deja en dist\ solo PyLore-<version>-Setup.exe.
rem Necesita Inno Setup 6 (https://jrsoftware.org/isinfo.php). Opciones: empaquetado\compilar.py --help
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "VENV=%~dp0.venv"
set "UV="
for /f "delims=" %%i in ('where uv 2^>nul') do if not defined UV set "UV=%%i"
if not defined UV if exist "%~dp0.herramientas\uv.exe" set "UV=%~dp0.herramientas\uv.exe"
"%VENV%\Scripts\python.exe" -c "import PyInstaller, pytest" >nul 2>&1
if errorlevel 1 (
  if not defined UV (
    echo Falta uv: abre antes PyLore con Iniciar_PyLore.bat ^(lo descarga^) o instalalo.
    pause
    exit /b 1
  )
  echo Preparando el entorno de compilacion...
  if not exist "%VENV%\Scripts\python.exe" "%UV%" venv --python 3.12 "%VENV%" || goto :error
  "%UV%" pip install --python "%VENV%\Scripts\python.exe" -r requirements-dev.txt || goto :error
)
"%VENV%\Scripts\python.exe" empaquetado\compilar.py %*
if errorlevel 1 goto :error
pause
exit /b 0

:error
echo.
echo La compilacion ha fallado. Revisa los mensajes de arriba.
pause
exit /b 1
