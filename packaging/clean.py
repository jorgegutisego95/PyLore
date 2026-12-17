"""Limpia lo que PyLore deja en el equipo, para empezar de cero (Windows y Linux).

Muestra cada grupo con su tamaño y pregunta antes de borrarlo. Nunca toca los PDF ni sus
traducciones. Las claves de API (en el llavero del sistema) solo se borran si se pide expresamente.

Uso (desde la carpeta de PyLore, o con los lanzadores pylore.sh clean / pylore.bat clean):
    python packaging/clean.py            pregunta grupo a grupo
    python packaging/clean.py --simular  solo enseña qué borraría
    python packaging/clean.py --si       borra todo salvo las claves, sin preguntar

Solo usa la biblioteca estándar: funciona aunque se haya borrado el entorno de Python de PyLore.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
WINDOWS = sys.platform.startswith("win")
PROVEEDORES = ("gemini", "openai", "anthropic")  # nombres con los que se guardan las claves


@dataclass
class Grupo:
    nombre: str
    explicacion: str
    rutas: list[Path] = field(default_factory=list)
    por_defecto: bool = True  # se incluye con --si

    @property
    def existentes(self) -> list[Path]:
        return [r for r in self.rutas if r.exists() or r.is_symlink()]


def _tamano(ruta: Path) -> int:
    if ruta.is_file() or ruta.is_symlink():
        return ruta.lstat().st_size
    total = 0
    for raiz, _dirs, archivos in os.walk(ruta):
        for a in archivos:
            try:
                total += (Path(raiz) / a).lstat().st_size
            except OSError:
                pass
    return total


def legible(n: float) -> str:
    for unidad in ("B", "KB", "MB", "GB"):
        if n < 1024 or unidad == "GB":
            return f"{n:.0f} {unidad}" if unidad == "B" else f"{n:.1f} {unidad}".replace(".", ",")
        n /= 1024
    return ""


def _version_actual() -> str:
    for linea in (RAIZ / "pylore" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if linea.startswith("__version__"):
            return linea.split("=")[1].strip().strip("\"'")
    return ""


def grupos(inicio: Path | None = None) -> list[Grupo]:
    """Lo que PyLore puede haber dejado en este equipo, agrupado por para qué sirve."""
    casa = inicio or Path.home()
    if WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA") or casa / "AppData" / "Local")
        datos_app = [local / "pylore"]
        accesos: list[Path] = []  # pylore.bat no crea accesos directos
        entorno = [RAIZ / ".venv"]
    else:
        datos_app = [Path(os.environ.get("XDG_DATA_HOME") or casa / ".local" / "share") / "pylore"]
        escritorios = {casa / "Escritorio", casa / "Desktop"}
        accesos = [casa / ".local" / "share" / "applications" / "pylore.desktop", *(e / "pylore.desktop" for e in escritorios)]
        entorno = [RAIZ / ".venv-linux"]
    version = _version_actual()
    carpetas_appimage = [RAIZ / "dist", casa / "Escritorio", casa / "Desktop", casa / "Descargas", casa / "Downloads"]
    antiguas = sorted({a for c in carpetas_appimage if c.is_dir()
                       for a in [*c.glob("PyLore-*.AppImage"), *c.glob("PyLore-*-Windows-x64.zip"), *c.glob("PyLore-*-Windows-x64-Setup.exe")]
                       if version and f"-{version}-" not in a.name})
    return [
        Grupo("Datos de la aplicación instalada", "Ajustes, cola, historial, consumo y perfil de la ventana de la "
              "AppImage o de Windows (instalada o portable). Se vuelve a crear vacío al abrir PyLore.", datos_app),
        Grupo("Datos al usarlo desde el código", "Lo mismo, pero de pylore.sh / pylore.bat (carpetas data/ y window/ "
              "dentro de PyLore, o datos/ y ventana/ de versiones anteriores).",
              [RAIZ / "data", RAIZ / "window", RAIZ / "datos", RAIZ / "ventana"]),
        Grupo("Caché del motor de traducción", "Modelos de maquetación y fuentes de BabelDOC, y traducciones en "
              "caché. Se descargan de nuevo (unos 300 MB) en la primera traducción.",
              [casa / ".cache" / "babeldoc", casa / ".cache" / "huggingface"]),
        Grupo("Entorno de Python del código", "Dependencias instaladas por pylore.sh / pylore.bat. Se reinstalan solas "
              "(unos minutos) la próxima vez que lo abras desde el código.", entorno),
        Grupo("Restos de compilación", "Carpetas intermedias de «pylore.sh build» / «pylore.bat build».",
              [RAIZ / "build", RAIZ / "packaging" / "build", RAIZ / ".pytest_cache", RAIZ / ".ruff_cache"]),
        Grupo("Accesos directos", "Del menú de aplicaciones y del escritorio. pylore.sh los vuelve a crear.", accesos),
        Grupo(f"Versiones antiguas de PyLore (se conserva la {version})", "AppImages, instaladores y .zip de versiones anteriores.",
              antiguas),
    ]


def _python_de_pylore() -> Path | None:
    for p in (RAIZ / ".venv-linux" / "bin" / "python", RAIZ / ".venv" / "Scripts" / "python.exe"):
        if p.exists():
            return p
    return None


def borrar_claves() -> None:
    """Quita las claves de API del llavero del sistema (necesita el entorno de PyLore, que trae keyring)."""
    python = _python_de_pylore()
    if python is None:
        print("  No se pueden quitar: hace falta el entorno de Python de PyLore. Quítalas desde Ajustes.")
        return
    codigo = (f"import keyring\nfor p in {PROVEEDORES!r}:\n    try:\n        keyring.delete_password('pylore', p); "
              "print('  Quitada:', p)\n    except Exception:\n        pass\n")
    subprocess.run([str(python), "-c", codigo], check=False)


def pylore_abierto() -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", int(os.environ.get("PYLORE_PUERTO") or 8765))) == 0


def borrar(ruta: Path) -> None:
    try:
        if ruta.is_dir() and not ruta.is_symlink():
            shutil.rmtree(ruta)
        else:
            ruta.unlink()
        print(f"  Borrado: {ruta}")
    except OSError as exc:
        print(f"  No se pudo borrar {ruta}: {exc}")


def preguntar(texto: str) -> bool:
    try:
        return input(f"{texto} [s/N] ").strip().lower() in ("s", "si", "sí", "y", "yes")
    except EOFError:
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Limpia lo que PyLore deja en el equipo (nunca tus PDF ni traducciones).")
    ap.add_argument("--simular", action="store_true", help="solo enseña qué se borraría")
    ap.add_argument("--si", action="store_true", help="borra todos los grupos sin preguntar (las claves no)")
    args = ap.parse_args(argv)

    if pylore_abierto() and not args.simular:
        print("PyLore está abierto. Ciérralo (y su ventana) antes de limpiar.")
        return 1
    print("Limpieza de PyLore. Tus PDF y sus traducciones (carpetas «traducidos») no se tocan.\n")
    total = 0
    for g in grupos():
        rutas = g.existentes
        if not rutas:
            continue
        tamano = sum(_tamano(r) for r in rutas)
        print(f"■ {g.nombre} — {legible(tamano)}\n  {g.explicacion}")
        for r in rutas:
            print(f"    {r}")
        if args.simular:
            print()
            continue
        if (args.si and g.por_defecto) or (not args.si and preguntar("  ¿Borrar?")):
            for r in rutas:
                borrar(r)
            total += tamano
        print()
    if not args.simular and not args.si and preguntar("¿Quitar también las claves de API guardadas en el llavero del sistema?"):
        borrar_claves()
    print("Simulación: no se ha borrado nada." if args.simular else f"Hecho. Espacio liberado: {legible(total)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
