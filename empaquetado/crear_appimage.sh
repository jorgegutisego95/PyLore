#!/usr/bin/env bash
# Crea dist/PyLore-<versión>-x86_64.AppImage a partir de la compilación de PyInstaller.
#
#   Normalmente se usa a través de empaquetado/compilar.py (o Compilar_PyLore.sh), que limpia antes.
#   empaquetado/crear_appimage.sh            # compila con PyInstaller y empaqueta
#   empaquetado/crear_appimage.sh --sin-compilar   # reutiliza dist/PyLore existente
#
# Requisitos: Python con requirements-dev.txt instalado (variable PYTHON, por defecto .venv-linux).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
RAIZ="$(pwd)"
PYTHON="${PYTHON:-$RAIZ/.venv-linux/bin/python}"
VERSION="$("$PYTHON" -c 'import pylore; print(pylore.__version__)')"
HERRAMIENTAS="$RAIZ/empaquetado/herramientas"
APPDIR="$RAIZ/build/PyLore.AppDir"

# Qt 6 necesita libxcb-cursor (no viene en todas las distribuciones): se incluye en el paquete.
LIBS="$RAIZ/empaquetado/linux-lib"
if ! ls "$LIBS"/libxcb-cursor.so.0 >/dev/null 2>&1; then
  echo "Obteniendo libxcb-cursor0 (paquete oficial, sin instalarlo)…"
  TMP="$(mktemp -d)"; (cd "$TMP" && apt-get download libxcb-cursor0 && dpkg-deb -x libxcb-cursor0_*.deb x)
  mkdir -p "$LIBS" && cp -L "$TMP"/x/usr/lib/x86_64-linux-gnu/libxcb-cursor.so.0 "$LIBS/" && rm -rf "$TMP"
fi

if [ "${1:-}" != "--sin-compilar" ]; then
  "$PYTHON" -m PyInstaller --noconfirm --clean --distpath "$RAIZ/dist" --workpath "$RAIZ/build/pyinstaller" empaquetado/PyLore.spec
fi

echo "Preparando AppDir…"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$RAIZ/dist/PyLore" "$APPDIR/usr/lib/pylore"
cp "$RAIZ/pylore/recursos/icono.png" "$APPDIR/pylore.png"
cp "$RAIZ/pylore/recursos/icono.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/pylore.png"
ln -sf pylore.png "$APPDIR/.DirIcon"
cat > "$APPDIR/pylore.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=PyLore
GenericName=Traductor de manuales de rol
Comment=Traduce manuales de rol en PDF a cualquier idioma conservando la maquetación
Exec=PyLore
Icon=pylore
Terminal=false
Categories=Office;Utility;
Keywords=PDF;traducir;rol;RPG;
StartupWMClass=PyLore
X-AppImage-Version=$VERSION
EOF
cp "$APPDIR/pylore.desktop" "$APPDIR/usr/share/applications/"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export LD_LIBRARY_PATH="$HERE/usr/lib/pylore/_internal/PyQt6/Qt6/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$HERE/usr/lib/pylore/PyLore" "$@"
EOF
chmod +x "$APPDIR/AppRun"

mkdir -p "$HERRAMIENTAS"
TOOL="$HERRAMIENTAS/appimagetool-x86_64.AppImage"
if [ ! -x "$TOOL" ]; then
  echo "Descargando appimagetool (oficial)…"
  curl -fsSL -o "$TOOL" "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
  chmod +x "$TOOL"
fi

SALIDA="$RAIZ/dist/PyLore-$VERSION-x86_64.AppImage"
# --appimage-extract-and-run: funciona aunque el sistema no tenga FUSE.
ARCH=x86_64 "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" "$SALIDA"
echo "AppImage creada: $SALIDA ($(du -h "$SALIDA" | cut -f1))"
