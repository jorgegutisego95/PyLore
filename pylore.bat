@echo off
rem PyLore - lanzador para Windows desde el codigo fuente.
rem   pylore.bat          abre PyLore (doble clic). La primera vez instala lo necesario (unos minutos).
rem   pylore.bat build    compila la version portatil desde cero en dist\ (opciones: packaging\build.py --help)
rem   pylore.bat clean    borra lo que PyLore deja en el equipo, preguntando grupo a grupo
rem                       (--simular: solo ensena que borraria; --si: todo salvo las claves)
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title PyLore
set "CARPETA=%~dp0"
set "VENV=%CARPETA%.venv"
set "MARCA=%VENV%\.requisitos.sha256"
set "UV_CACHE_DIR=%CARPETA%.uv_cache"
set "UV_PYTHON_INSTALL_DIR=%CARPETA%.uv_python"
set "ORDEN=%~1"
set "RESTO="
shift
:argumentos
if "%~1"=="" goto :fin_argumentos
set RESTO=%RESTO% %1
shift
goto :argumentos
:fin_argumentos
if /i "%ORDEN%"=="clean" goto :limpiar
if /i "%ORDEN%"=="build" goto :obtener_uv
if not "%ORDEN%"=="" (
  echo Uso: pylore.bat [build^|clean]   ^(sin nada, abre PyLore^)
  exit /b 2
)

:obtener_uv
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

if /i "%ORDEN%"=="build" goto :compilar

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

:compilar
"%VENV%\Scripts\python.exe" -c "import PyInstaller, pytest" >nul 2>&1
if errorlevel 1 (
  echo Preparando el entorno de compilacion...
  if not exist "%VENV%\Scripts\python.exe" "%UV%" venv --python 3.12 "%VENV%" || goto :error
  "%UV%" pip install --python "%VENV%\Scripts\python.exe" -r requirements-dev.txt || goto :error
)
"%VENV%\Scripts\python.exe" packaging\build.py%RESTO%
if errorlevel 1 goto :error
exit /b 0

:limpiar
set "UV="
for /f "delims=" %%i in ('where uv 2^>nul') do if not defined UV set "UV=%%i"
if not defined UV if exist "%CARPETA%.herramientas\uv.exe" set "UV=%CARPETA%.herramientas\uv.exe"
if defined UV (
  "%UV%" run --no-project --python 3.12 python packaging\clean.py%RESTO%
) else (
  py -3 packaging\clean.py%RESTO% 2>nul || python packaging\clean.py%RESTO%
)
exit /b %errorlevel%

:error
echo.
echo No se pudo completar. Revisa los mensajes de arriba y tu conexion a internet.
pause
exit /b 1
