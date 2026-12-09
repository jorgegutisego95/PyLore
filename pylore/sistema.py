"""Abrir enlaces y archivos con los programas del sistema (navegador, visor de PDF, explorador).

En la AppImage (y en cualquier compilación de PyInstaller en Linux) el programa arranca con
`LD_LIBRARY_PATH` apuntando a sus propias bibliotecas. Si se hereda tal cual, el navegador del
sistema (o flatpak, que lo lanza) carga esas bibliotecas en vez de las suyas y falla con errores
como «symbol lookup error … g_once_init_leave_pointer». Por eso los programas externos se lanzan
con el entorno limpio: sin las rutas que apuntan dentro del paquete.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

log = logging.getLogger("pylore.sistema")

_LISTAS = ("LD_LIBRARY_PATH", "PATH", "XDG_DATA_DIRS", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "GI_TYPELIB_PATH",
           "GIO_MODULE_DIR", "GST_PLUGIN_PATH", "PYTHONPATH")


def _raices_del_paquete() -> list[str]:
    raices = [getattr(sys, "_MEIPASS", ""), os.environ.get("APPDIR", "")]
    if getattr(sys, "frozen", False):
        raices.append(str(Path(sys.executable).resolve().parent))
    return [os.path.normpath(r) for r in raices if r]


def _dentro(valor: str, raices: list[str]) -> bool:
    v = os.path.normpath(valor)
    return any(v == r or v.startswith(r + os.sep) for r in raices)


def entorno_externo(entorno: dict[str, str] | None = None, raices: list[str] | None = None) -> dict[str, str]:
    """Copia del entorno sin nada que apunte dentro del paquete de PyLore."""
    env = dict(os.environ if entorno is None else entorno)
    raices = _raices_del_paquete() if raices is None else raices
    if not raices:
        return env
    for clave in list(env):
        if clave.endswith("_ORIG"):
            continue
        valor = env[clave]
        if clave in _LISTAS:
            # PyInstaller guarda el valor original en <VAR>_ORIG; si no, se quitan los trozos del paquete.
            base = env.get(clave + "_ORIG", valor)
            partes = [p for p in base.split(os.pathsep) if p and not _dentro(p, raices)]
            if partes:
                env[clave] = os.pathsep.join(partes)
            else:
                env.pop(clave)
        elif any(r in valor for r in raices):
            env.pop(clave)
    return env


def _lanzar(objetivo: str) -> bool:
    if sys.platform.startswith("win"):
        os.startfile(objetivo)  # type: ignore[attr-defined]  # noqa: S606
        return True
    orden = "open" if sys.platform == "darwin" else "xdg-open"
    if not shutil.which(orden):
        return False
    subprocess.Popen(  # noqa: S603
        [orden, objetivo], env=entorno_externo(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    )
    return True


def abrir_url(url: str) -> bool:
    """Abre un enlace en el navegador predeterminado. False si no se ha podido."""
    try:
        if _lanzar(url):
            return True
    except OSError:
        log.exception("No se pudo abrir %s con el sistema", url)
    return webbrowser.open(url)


def abrir_ruta(ruta: Path) -> None:
    """Abre un archivo o carpeta con el programa predeterminado del sistema."""
    if not _lanzar(str(ruta)):
        raise OSError(f"No hay un programa para abrir {ruta}")
