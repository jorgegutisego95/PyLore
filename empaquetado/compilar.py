"""Compila PyLore desde cero y deja en dist/ solo el archivo final.

    python empaquetado/compilar.py                 # limpia, prueba, compila y empaqueta
    python empaquetado/compilar.py --sin-pruebas   # sin pasar las pruebas antes
    python empaquetado/compilar.py --solo-limpiar  # solo borra los restos de compilaciones
    python empaquetado/compilar.py --conservar     # no borra la carpeta intermedia dist/PyLore

Linux   → dist/PyLore-<versión>-x86_64.AppImage   (con empaquetado/crear_appimage.sh)
Windows → dist/PyLore-<versión>-Setup.exe         (con Inno Setup 6: https://jrsoftware.org/isinfo.php)

Se borran build/, dist/ y las cachés de Python y de las herramientas de prueba. Se conservan las
descargas que se reutilizan (empaquetado/herramientas y empaquetado/linux-lib). Lo usa también
GitHub Actions (.github/workflows/publicar.yml), así que lo que se compila aquí es lo que se publica.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DIST = RAIZ / "dist"
BUILD = RAIZ / "build"
ES_WINDOWS = sys.platform.startswith("win")
CACHES = (".pytest_cache", ".ruff_cache", ".mypy_cache")


def paso(texto: str) -> None:
    print(f"\n==> {texto}", flush=True)


def tamano(ruta: Path) -> int:
    if ruta.is_file():
        return ruta.stat().st_size
    return sum(f.stat().st_size for f in ruta.rglob("*") if f.is_file() and not f.is_symlink())


def borrar(ruta: Path) -> int:
    if not ruta.exists():
        return 0
    liberado = tamano(ruta)
    if ruta.is_dir():
        shutil.rmtree(ruta)
    else:
        ruta.unlink()
    return liberado


def limpiar() -> None:
    paso("Borrando restos de compilaciones anteriores")
    liberado = borrar(BUILD) + borrar(DIST)
    for nombre in CACHES:
        liberado += borrar(RAIZ / nombre)
    for carpeta in ("pylore", "tests", "empaquetado"):
        for cache in (RAIZ / carpeta).rglob("__pycache__"):
            liberado += borrar(cache)
    print(f"    Liberados {liberado / 1024**2:,.0f} MB.".replace(",", "."))


def ejecutar(orden: list[str], **kwargs) -> None:
    print("    $ " + " ".join(str(o) for o in orden), flush=True)
    subprocess.run(orden, cwd=RAIZ, check=True, **kwargs)


def version() -> str:
    for linea in (RAIZ / "pylore" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if linea.startswith("__version__"):
            return linea.split("=", 1)[1].strip().strip('"')
    raise SystemExit("No se encuentra __version__ en pylore/__init__.py")


def pruebas() -> None:
    paso("Pasando las pruebas (si fallan, no se compila)")
    ejecutar([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"])


def pyinstaller() -> None:
    paso("Compilando con PyInstaller")
    ejecutar([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
              "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"), "empaquetado/PyLore.spec"])


def iscc() -> str:
    candidatos = [shutil.which("iscc"), shutil.which("ISCC")]
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base:
            candidatos.append(str(Path(base) / "Inno Setup 6" / "ISCC.exe"))
    for c in candidatos:
        if c and Path(c).is_file():
            return c
    raise SystemExit("No se encuentra Inno Setup 6 (ISCC.exe). Instálalo desde https://jrsoftware.org/isinfo.php "
                     "o con «choco install innosetup» y vuelve a ejecutar este script.")


def empaquetar(v: str) -> Path:
    if ES_WINDOWS:
        paso("Creando el instalador de Windows (Inno Setup)")
        ejecutar([iscc(), f"/DVersion={v}", str(RAIZ / "empaquetado" / "instalador.iss")])
        return DIST / f"PyLore-{v}-Setup.exe"
    paso("Creando la AppImage de Linux")
    ejecutar(["bash", "empaquetado/crear_appimage.sh", "--sin-compilar"], env={**os.environ, "PYTHON": sys.executable})
    return DIST / f"PyLore-{v}-x86_64.AppImage"


def main() -> int:
    p = argparse.ArgumentParser(description="Compila PyLore y deja en dist/ solo el archivo final.")
    p.add_argument("--sin-pruebas", action="store_true", help="No pasar las pruebas antes de compilar.")
    p.add_argument("--solo-limpiar", action="store_true", help="Solo borrar los restos de compilaciones.")
    p.add_argument("--conservar", action="store_true", help="No borrar la carpeta intermedia dist/PyLore ni build/.")
    args = p.parse_args()

    for flujo in (sys.stdout, sys.stderr):  # consolas de Windows en cp1252: que los acentos no rompan nada
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8", errors="replace")
    inicio = time.monotonic()
    limpiar()
    if args.solo_limpiar:
        return 0
    v = version()
    print(f"    PyLore {v} · {sys.platform} · Python {sys.version.split()[0]}")
    try:
        if not args.sin_pruebas:
            pruebas()
        pyinstaller()
        final = empaquetar(v)
    except subprocess.CalledProcessError as exc:
        print(f"\nERROR: falló «{' '.join(str(o) for o in exc.cmd)}» (código {exc.returncode}).", file=sys.stderr)
        return exc.returncode or 1
    if not final.is_file():
        print(f"\nERROR: no se ha generado {final}.", file=sys.stderr)
        return 1
    if not args.conservar:
        paso("Borrando archivos intermedios")
        borrar(DIST / "PyLore")
        borrar(BUILD)
    minutos = (time.monotonic() - inicio) / 60
    print(f"\nListo en {minutos:.1f} min: {final} ({final.stat().st_size / 1024**2:,.0f} MB)".replace(",", "."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
