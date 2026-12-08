"""Resolución de rutas compatible con Windows, Linux, PyInstaller y AppImage.

Hay dos tipos de carpetas:

- `carpeta_app()`: la del programa. En desarrollo, la del proyecto; empaquetado, la del ejecutable
  (que puede ser de solo lectura: «Archivos de programa», el interior de un AppImage…).
- `carpeta_usuario()`: donde el programa ESCRIBE (ajustes, historial, cola, registro, glosario).
  * En desarrollo, o si junto al ejecutable hay un fichero `portable.txt`: la carpeta del programa.
  * Instalado: la carpeta de datos del usuario
    (Windows: %LOCALAPPDATA%\\PyLore · Linux: ~/.local/share/pylore).

`recurso()` apunta a ficheros de solo lectura incluidos en el paquete (HTML, CSS, JS, iconos).
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

CARPETA_TRADUCIDOS = "traducidos"
NOMBRE_LOG = "pylore.log"
NOMBRE_GLOSARIO = "glosario.csv"
NOMBRE_ENV = ".env"
NOMBRE_APP_CARPETA = "PyLore" if sys.platform.startswith("win") else "pylore"


def esta_empaquetado() -> bool:
    return bool(getattr(sys, "frozen", False))


def carpeta_app() -> Path:
    if esta_empaquetado():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def es_portable() -> bool:
    return not esta_empaquetado() or (carpeta_app() / "portable.txt").is_file()


def carpeta_usuario() -> Path:
    if es_portable():
        ruta = carpeta_app()
    else:
        from platformdirs import user_data_dir

        ruta = Path(user_data_dir(NOMBRE_APP_CARPETA, appauthor=False, roaming=False))
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def carpeta_paquete() -> Path:
    """Carpeta del paquete `traductor` (o su copia extraída por PyInstaller)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "pylore"
    return Path(__file__).resolve().parent


def recurso(*partes: str) -> Path:
    return carpeta_paquete().joinpath(*partes)


def carpeta_datos() -> Path:
    """Datos que cambian: ajustes, historial, cola y trabajos en curso."""
    ruta = carpeta_usuario() / "datos"
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def carpeta_trabajo(id_trabajo: str) -> Path:
    """Ficheros intermedios de un trabajo (tramos traducidos, PDF parcial para la vista previa)."""
    ruta = carpeta_datos() / "trabajos" / id_trabajo
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def carpeta_biblioteca() -> Path:
    """Donde se guardan los PDF que se arrastran a la ventana."""
    if es_portable():
        ruta = carpeta_app() / "manuales"
    else:
        from platformdirs import user_documents_dir

        ruta = Path(user_documents_dir()) / "PyLore"
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def ruta_log() -> Path:
    return carpeta_usuario() / NOMBRE_LOG


def ruta_glosario_usuario() -> Path:
    """Glosario editable por el usuario. La primera vez se copia el de ejemplo incluido."""
    destino = carpeta_usuario() / NOMBRE_GLOSARIO
    if not destino.exists():
        for origen in (carpeta_app() / NOMBRE_GLOSARIO, recurso("recursos", NOMBRE_GLOSARIO)):
            if origen.is_file() and origen.resolve() != destino.resolve():
                shutil.copyfile(origen, destino)
                break
    return destino


def carpeta_salida_para(pdf: Path) -> Path:
    return pdf.parent / CARPETA_TRADUCIDOS


def es_salida_generada(pdf: Path) -> bool:
    """True para PDFs generados por la app (no deben volver a traducirse)."""
    if CARPETA_TRADUCIDOS in {p.lower() for p in pdf.parts}:
        return True
    from .idiomas import DESTINOS, sufijo_archivo

    nombre = pdf.name.lower()
    # Las salidas van siempre a «traducidos/»; por nombre solo se reconocen las inequívocas.
    bilingues = tuple(f"{sufijo_archivo(i.codigo)}-bilingue.pdf" for i in DESTINOS)
    return nombre.endswith(("-es.pdf", ".preocr.pdf", "-mono.pdf", "-dual.pdf", *bilingues))


def configurar_cache_modelos() -> None:
    """Mantiene la caché de HuggingFace en la carpeta de usuario si nadie la ha fijado."""
    os.environ.setdefault("HF_HOME", str(carpeta_usuario() / ".cache" / "huggingface"))
