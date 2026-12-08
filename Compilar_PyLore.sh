#!/usr/bin/env bash
# PyLore — compila la AppImage desde cero (Linux). Borra los restos de compilaciones anteriores y
# deja en dist/ solo PyLore-<versión>-x86_64.AppImage. Opciones: ver empaquetado/compilar.py --help.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
VENV=".venv-linux"
UV="$(command -v uv || true)"
[ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
[ -z "$UV" ] && [ -x ".herramientas/uv" ] && UV=".herramientas/uv"
if [ ! -x "$VENV/bin/python" ] || ! "$VENV/bin/python" -c "import PyInstaller, pytest" 2>/dev/null; then
  [ -n "$UV" ] || { echo "Falta uv: abre antes PyLore con Iniciar_PyLore.sh (lo descarga) o instálalo."; exit 1; }
  echo "Preparando el entorno de compilación…"
  [ -x "$VENV/bin/python" ] || "$UV" venv --python 3.12 "$VENV"
  "$UV" pip install --python "$VENV/bin/python" -r requirements-dev.txt
fi
"$VENV/bin/python" empaquetado/compilar.py "$@"
