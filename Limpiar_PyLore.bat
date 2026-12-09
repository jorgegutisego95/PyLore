@echo off
rem PyLore - borra lo que PyLore deja en el equipo (datos, caches, entorno y versiones antiguas),
rem preguntando grupo a grupo. Nunca toca tus PDF ni sus traducciones.
rem Opciones: --simular (solo ensena que borraria), --si (todo salvo las claves, sin preguntar).
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "UV="
for /f "delims=" %%i in ('where uv 2^>nul') do if not defined UV set "UV=%%i"
if not defined UV if exist "%~dp0.herramientas\uv.exe" set "UV=%~dp0.herramientas\uv.exe"
if defined UV (
  "%UV%" run --no-project --python 3.12 python empaquetado\limpiar.py %*
) else (
  py -3 empaquetado\limpiar.py %* 2>nul || python empaquetado\limpiar.py %*
)
pause
