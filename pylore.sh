#!/usr/bin/env bash
# PyLore — lanzador para Linux (desde el código fuente).
#   ./pylore.sh          abre PyLore (doble clic → «Ejecutar»). La primera vez instala lo necesario
#                        (unos minutos) y crea un acceso directo en el menú y en el escritorio.
#   ./pylore.sh build    compila la AppImage desde cero en dist/ (opciones: packaging/build.py --help)
#   ./pylore.sh clean    borra lo que PyLore deja en el equipo, preguntando grupo a grupo
#                        (--simular: solo enseña qué borraría; --si: todo salvo las claves)
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
CARPETA="$(pwd)"
VENV="$CARPETA/.venv-linux"
MARCA="$VENV/.requisitos.sha256"

case "${1:-}" in
  clean)
    shift
    python3 packaging/clean.py "$@"
    exit $? ;;
  build)
    shift
    set -e
    UV="$(command -v uv || true)"
    [ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
    [ -z "$UV" ] && [ -x ".herramientas/uv" ] && UV=".herramientas/uv"
    if [ ! -x "$VENV/bin/python" ] || ! "$VENV/bin/python" -c "import PyInstaller, pytest" 2>/dev/null; then
      [ -n "$UV" ] || { echo "Falta uv: abre antes PyLore con ./pylore.sh (lo descarga) o instálalo."; exit 1; }
      echo "Preparando el entorno de compilación…"
      [ -x "$VENV/bin/python" ] || "$UV" venv --python 3.12 "$VENV"
      "$UV" pip install --python "$VENV/bin/python" -r requirements-dev.txt
    fi
    exec "$VENV/bin/python" packaging/build.py "$@" ;;
  "") ;;
  *)
    echo "Uso: ./pylore.sh [build|clean] (sin nada, abre PyLore)"; exit 2 ;;
esac

# Carpeta de datos con el nombre de las versiones anteriores (datos/ → data/).
[ -d "$CARPETA/datos" ] && [ ! -e "$CARPETA/data" ] && mv "$CARPETA/datos" "$CARPETA/data"
mkdir -p "$CARPETA/data"
REGISTRO="$CARPETA/data/startup.log"
exec >>"$REGISTRO" 2>&1
echo "=== $(date '+%F %T') Arranque ==="

avisar() {  # Mensaje visible aunque no haya terminal.
  if command -v zenity >/dev/null; then zenity --"$1" --title="PyLore" --text="$2" --width=420 2>/dev/null
  elif command -v notify-send >/dev/null; then notify-send "PyLore" "$2"
  else echo "$2"; fi
}

# 1) uv (gestor de Python). Se usa el del sistema o se descarga el binario oficial.
UV="$(command -v uv || true)"
[ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
[ -z "$UV" ] && [ -x "$CARPETA/.herramientas/uv" ] && UV="$CARPETA/.herramientas/uv"
if [ -z "$UV" ]; then
  echo "Descargando uv…"
  mkdir -p "$CARPETA/.herramientas" && cd "$CARPETA/.herramientas" || exit 1
  ARCH="$(uname -m)"; [ "$ARCH" = "aarch64" ] || ARCH="x86_64"
  F="uv-${ARCH}-unknown-linux-gnu.tar.gz"
  if curl -fsSLO "https://github.com/astral-sh/uv/releases/latest/download/$F" \
     && curl -fsSLO "https://github.com/astral-sh/uv/releases/latest/download/$F.sha256" \
     && sha256sum -c "$F.sha256"; then
    tar xzf "$F" --strip-components=1 && UV="$CARPETA/.herramientas/uv"
  fi
  cd "$CARPETA" || exit 1
  if [ -z "$UV" ]; then avisar error "No se pudo descargar uv. Comprueba tu conexión a internet."; exit 1; fi
fi

# 2) Entorno de Python con las dependencias (solo si cambió requirements.txt).
HASH="$(sha256sum requirements.txt | cut -d' ' -f1)"
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$MARCA" 2>/dev/null)" != "$HASH" ]; then
  echo "Instalando dependencias…"
  (
    "$UV" venv --clear --python 3.12 "$VENV" && \
    "$UV" pip install --python "$VENV/bin/python" -r requirements.txt && \
    echo "$HASH" > "$MARCA"
  ) &
  PID=$!
  if command -v zenity >/dev/null; then
    ( while kill -0 $PID 2>/dev/null; do echo "#Preparando el programa por primera vez (puede tardar varios minutos)…"; sleep 2; done ) \
      | zenity --progress --pulsate --auto-close --no-cancel --title="PyLore" --width=420 2>/dev/null
  else
    avisar info "Preparando el programa por primera vez. Puede tardar varios minutos…"
  fi
  if ! wait $PID; then avisar error "No se pudo instalar. Revisa data/startup.log."; exit 1; fi
fi

# 3) Acceso directo en el menú y el escritorio (con rutas absolutas).
DESKTOP_FILE="[Desktop Entry]
Type=Application
Name=PyLore
Comment=Traduce manuales de rol en PDF a cualquier idioma
Exec=\"$CARPETA/pylore.sh\"
Icon=$CARPETA/pylore/resources/icon.png
StartupWMClass=PyLore
Terminal=false
Categories=Office;Utility;"
mkdir -p "$HOME/.local/share/applications"
echo "$DESKTOP_FILE" > "$HOME/.local/share/applications/pylore.desktop"
ESCRITORIO="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Escritorio")"
if [ -d "$ESCRITORIO" ]; then
  echo "$DESKTOP_FILE" > "$ESCRITORIO/pylore.desktop"
  chmod +x "$ESCRITORIO/pylore.desktop"
  gio set "$ESCRITORIO/pylore.desktop" metadata::trusted true 2>/dev/null || true
fi

# 4) Arranca PyLore (abre su ventana) desligado de cualquier terminal.
EXTRA=""; [ "${PYLORE_SIN_VENTANA:-0}" = "1" ] && EXTRA="--sin-navegador"
cd "$CARPETA" && nohup "$VENV/bin/python" -m pylore --web $EXTRA >>"$REGISTRO" 2>&1 &
disown
