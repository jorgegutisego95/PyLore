"""Compila PyLore desde cero y deja en dist/ solo el archivo final.

    python packaging/build.py                 # limpia, prueba, compila y empaqueta
    python packaging/build.py --sin-pruebas   # sin pasar las pruebas antes
    python packaging/build.py --solo-limpiar  # solo borra los restos de compilaciones
    python packaging/build.py --conservar     # no borra la carpeta intermedia dist/PyLore

Linux   → dist/PyLore-<versión>-x86_64.AppImage   (con packaging/appimage.sh)
Windows → dist/PyLore-<versión>-Portable-Windows-x64.zip  (portable: se descomprime y se abre PyLore.exe)
          dist/PyLore-<versión>-Windows-x64-Setup.exe     (instalador; necesita Inno Setup 6)
macOS   → dist/PyLore-<versión>-macOS-arm64.zip   (PyLore.app, para Mac con Apple Silicon)

Se borran build/, dist/ y las cachés de Python y de las herramientas de prueba. Se conservan las
descargas que se reutilizan (packaging/herramientas y packaging/linux-lib). Lo usa también
GitHub Actions (.github/workflows/release.yml), así que lo que se compila aquí es lo que se publica.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DIST = RAIZ / "dist"
BUILD = RAIZ / "build"
ES_WINDOWS = sys.platform.startswith("win")
ES_MAC = sys.platform == "darwin"
ES_LINUX = sys.platform.startswith("linux")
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
    for carpeta in ("pylore", "tests", "packaging"):
        for cache in (RAIZ / carpeta).rglob("__pycache__"):
            liberado += borrar(cache)
    print(f"    Liberados {liberado / 1024**2:,.0f} MB.".replace(",", "."))


def ejecutar(orden: list[str], **kwargs) -> None:
    print("    $ " + " ".join(str(o) for o in orden), flush=True)
    kwargs.setdefault("cwd", RAIZ)
    subprocess.run(orden, check=True, **kwargs)


def version() -> str:
    for linea in (RAIZ / "pylore" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if linea.startswith("__version__"):
            return linea.split("=", 1)[1].strip().strip('"')
    raise SystemExit("No se encuentra __version__ en pylore/__init__.py")


def pruebas() -> None:
    paso("Pasando las pruebas (si fallan, no se compila)")
    ejecutar([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"])


LIBXCB_CURSOR = RAIZ / "packaging" / "linux-lib" / "libxcb-cursor.so.0"


def obtener_libxcb_cursor() -> None:
    """Qt 6 necesita libxcb-cursor para abrir la ventana y muchas distribuciones no la traen. Se baja
    el paquete oficial de la distribución (sin instalarlo) ANTES de PyInstaller, que la mete en el paquete."""
    if LIBXCB_CURSOR.is_file():
        return
    paso("Obteniendo libxcb-cursor0 (paquete oficial, sin instalarlo)")
    with tempfile.TemporaryDirectory() as tmp:
        ejecutar(["apt-get", "download", "libxcb-cursor0"], cwd=tmp)
        deb = next(Path(tmp).glob("libxcb-cursor0_*.deb"))
        ejecutar(["dpkg-deb", "-x", str(deb), str(Path(tmp) / "x")])
        origen = next((Path(tmp) / "x").rglob("libxcb-cursor.so.0"))
        LIBXCB_CURSOR.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origen.resolve(), LIBXCB_CURSOR)


def modelos_ocr() -> None:
    """RapidOCR descarga sus modelos (~15 MB) la primera vez que se usa, dentro de su carpeta de
    paquete. En el programa compilado esa carpeta es de solo lectura (AppImage) o puede no tener red:
    se descargan aquí, antes de PyInstaller, para que vayan dentro."""
    paso("Descargando los modelos del OCR (RapidOCR)")
    ejecutar([sys.executable, "-c", "from rapidocr import RapidOCR; RapidOCR()"])


def pyinstaller() -> None:
    if ES_MAC and platform.machine() != "arm64":
        raise SystemExit("ERROR: la versión de macOS se compila en un Mac con Apple Silicon (arm64).")
    if ES_LINUX:
        obtener_libxcb_cursor()
    modelos_ocr()
    paso("Compilando con PyInstaller")
    ejecutar([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
              "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"), "packaging/pylore.spec"])
    if not list((DIST / "PyLore").rglob("rapidocr/models/*.onnx")):
        raise SystemExit("ERROR: los modelos del OCR no han entrado en el paquete: el OCR no funcionaría.")
    if ES_LINUX and not list((DIST / "PyLore").rglob("libxcb-cursor.so.0")):
        raise SystemExit("ERROR: libxcb-cursor.so.0 no ha entrado en el paquete: la ventana no abriría.")
    if ES_MAC and not (DIST / "PyLore.app" / "Contents" / "MacOS" / "PyLore").is_file():
        raise SystemExit("ERROR: no se ha generado dist/PyLore.app.")


def comprimir_portatil(carpeta: Path, destino: Path) -> Path:
    """Zip con la carpeta del programa dentro (PyLore/PyLore.exe…) y la marca `portable.txt`, que hace
    que PyLore guarde sus datos en esa misma carpeta. Va dentro de `_internal`: junto al ejecutable se borraba
    por error y los datos quedaban «perdidos» en otra carpeta."""
    destino.unlink(missing_ok=True)
    archivo = Path(shutil.make_archive(str(destino.with_suffix("")), "zip", root_dir=carpeta.parent, base_dir=carpeta.name))
    with zipfile.ZipFile(archivo, "a") as z:  # la marca solo va en el zip: el instalador sale de la misma carpeta
        z.writestr(f"{carpeta.name}/_internal/portable.txt",
                   "Versión portable: PyLore guarda sus datos en esta carpeta. No borres este archivo.\r\n")
    return archivo


def comprimir_app(app: Path, destino: Path) -> Path:
    """Zip con «PyLore.app» dentro. Con `ditto` (la herramienta de Apple), que conserva los enlaces
    simbólicos y los permisos de los frameworks de Qt; antes se firma de forma local («ad hoc»), que
    es lo mínimo para que un Mac con Apple Silicon la abra."""
    destino.unlink(missing_ok=True)
    ejecutar(["codesign", "--force", "--deep", "--sign", "-", str(app)])
    ejecutar(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(app), str(destino)])
    return destino


def empaquetar(v: str) -> Path:
    if ES_MAC:
        paso("Creando el zip de macOS (PyLore.app)")
        return comprimir_app(DIST / "PyLore.app", DIST / f"PyLore-{v}-macOS-arm64.zip")
    if ES_WINDOWS:
        paso("Creando el zip portable de Windows")
        return comprimir_portatil(DIST / "PyLore", DIST / f"PyLore-{v}-Portable-Windows-x64.zip")
    paso("Creando la AppImage de Linux")
    ejecutar(["bash", "packaging/appimage.sh", "--sin-compilar"], env={**os.environ, "PYTHON": sys.executable})
    return DIST / f"PyLore-{v}-x86_64.AppImage"


def buscar_iscc() -> str | None:
    """El compilador de Inno Setup: en el PATH o donde lo deja su instalador."""
    encontrado = shutil.which("iscc")
    if encontrado:
        return encontrado
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            for carpeta in (Path(base), Path(base) / "Programs"):
                if (carpeta / "Inno Setup 6" / "ISCC.exe").is_file():
                    return str(carpeta / "Inno Setup 6" / "ISCC.exe")
    return None


def crear_instalador(v: str, iscc: str) -> Path:
    paso("Creando el instalador de Windows")
    ejecutar([iscc, f"/DVersion={v}", f"/DOrigen={DIST / 'PyLore'}", f"/DSalida={DIST}", str(RAIZ / "packaging" / "pylore.iss")])
    return DIST / f"PyLore-{v}-Windows-x64-Setup.exe"


def main() -> int:
    p = argparse.ArgumentParser(description="Compila PyLore y deja en dist/ solo el archivo final.")
    p.add_argument("--sin-pruebas", action="store_true", help="No pasar las pruebas antes de compilar.")
    p.add_argument("--solo-limpiar", action="store_true", help="Solo borrar los restos de compilaciones.")
    p.add_argument("--conservar", action="store_true", help="No borrar la carpeta intermedia dist/PyLore ni build/.")
    p.add_argument("--sin-instalador", action="store_true", help="Windows: solo el zip portable (no hace falta Inno Setup).")
    args = p.parse_args()

    for flujo in (sys.stdout, sys.stderr):  # consolas de Windows en cp1252: que los acentos no rompan nada
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8", errors="replace")
    inicio = time.monotonic()
    limpiar()
    if args.solo_limpiar:
        return 0
    v = version()
    iscc = buscar_iscc() if ES_WINDOWS and not args.sin_instalador else None
    if ES_WINDOWS and not args.sin_instalador and iscc is None:  # antes de compilar, no después
        print("\nERROR: falta Inno Setup 6 (https://jrsoftware.org/isdl.php). Para compilar solo el portable: --sin-instalador.",
              file=sys.stderr)
        return 1
    print(f"    PyLore {v} · {sys.platform} · Python {sys.version.split()[0]}")
    try:
        if not args.sin_pruebas:
            pruebas()
        pyinstaller()
        finales = [empaquetar(v)]
        if iscc:
            finales.append(crear_instalador(v, iscc))
    except subprocess.CalledProcessError as exc:
        print(f"\nERROR: falló «{' '.join(str(o) for o in exc.cmd)}» (código {exc.returncode}).", file=sys.stderr)
        return exc.returncode or 1
    for final in finales:
        if not final.is_file():
            print(f"\nERROR: no se ha generado {final}.", file=sys.stderr)
            return 1
    if not args.conservar:
        paso("Borrando archivos intermedios")
        borrar(DIST / "PyLore")
        borrar(DIST / "PyLore.app")
        borrar(BUILD)
    minutos = (time.monotonic() - inicio) / 60
    for final in finales:
        print(f"\nListo en {minutos:.1f} min: {final} ({final.stat().st_size / 1024**2:.0f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
