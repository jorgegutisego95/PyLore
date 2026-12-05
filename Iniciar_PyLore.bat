@echo off
rem PyLore - lanzador para Windows desde el codigo fuente (doble clic).
rem La primera vez instala lo necesario (unos minutos). Despues solo abre el navegador.
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title PyLore
set "CARPETA=%~dp0"
set "VENV=%CARPETA%.venv"
set "MARCA=%VENV%\.requisitos.sha256"
set "UV_CACHE_DIR=%CARPETA%.uv_cache"
set "UV_PYTHON_INSTALL_DIR=%CARPETA%.uv_python"
if not exist "%CARPETA%datos" mkdir "%CARPETA%datos"

rem 1) uv: el del sistema o el descargado en .herramientas
set "UV="
for /f "delims=" %%i in ('where uv 2^>nul') do if not defined UV set "UV=%%i"
if not defined UV if exist "%CARPETA%.herramientas\uv.exe" set "UV=%CARPETA%.herramientas\uv.exe"
if not defined UV (
  echo Descargando uv ^(gestor de Python^)...
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ErrorActionPreference='Stop'; $d='%CARPETA%.herramientas'; New-Item -ItemType Directory -Force $d | Out-Null;" ^
    "$z=Join-Path $d 'uv.zip'; Invoke-WebRequest 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $z;" ^
    "$h=(Invoke-WebRequest 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip.sha256' -UseBasicParsing).Content.ToString().Split(' ')[0].Trim();" ^
    "if ((Get-FileHash $z -Algorithm SHA256).Hash -ne $h.ToUpper()) { throw 'Suma de comprobacion incorrecta' };" ^
    "Expand-Archive -Force $z $d; Remove-Item $z"
  if exist "%CARPETA%.herramientas\uv.exe" set "UV=%CARPETA%.herramientas\uv.exe"
)
if not defined UV (
  echo.
  echo No se pudo descargar uv. Comprueba tu conexion a internet.
  pause
  exit /b 1
)

rem 2) Entorno de Python (solo si cambio requirements.txt)
set "HASH="
for /f "skip=1 delims=" %%h in ('certutil -hashfile "%CARPETA%requirements.txt" SHA256') do if not defined HASH set "HASH=%%h"
set "HASH=%HASH: =%"
set "PREVIO="
if exist "%MARCA%" set /p PREVIO=<"%MARCA%"
if not exist "%VENV%\Scripts\pythonw.exe" set "PREVIO="
if not "%PREVIO%"=="%HASH%" (
  echo Preparando el programa por primera vez. Puede tardar varios minutos...
  "%UV%" venv --clear --python 3.12 "%VENV%" || goto :error
  "%UV%" pip install --python "%VENV%\Scripts\python.exe" -r "%CARPETA%requirements.txt" || goto :error
  > "%MARCA%" echo %HASH%
)

rem 3) Arrancar sin ventana de consola; PyLore abre su propia ventana.
start "" /D "%CARPETA%" "%VENV%\Scripts\pythonw.exe" -m pylore --web
exit /b 0

:error
echo.
echo No se pudo instalar el programa. Revisa tu conexion y vuelve a intentarlo.
pause
exit /b 1
