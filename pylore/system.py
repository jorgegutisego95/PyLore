"""Resolución de rutas compatible con Windows, Linux, PyInstaller y AppImage.

Hay dos tipos de carpetas:

- `carpeta_app()`: la del programa. En desarrollo, la del proyecto; empaquetado, la del ejecutable
  (que puede ser de solo lectura: «Archivos de programa», el interior de un AppImage…).
- `carpeta_usuario()`: donde el programa ESCRIBE (ajustes, historial, cola, registro, glosario).
  * En desarrollo, o en la versión portable (con `portable.txt`, dentro de `_internal`): la carpeta del programa.
  * Instalado: la carpeta de datos del usuario
    (Windows: %LOCALAPPDATA%\\PyLore · Linux: ~/.local/share/pylore).

`recurso()` apunta a ficheros de solo lectura incluidos en el paquete (HTML, CSS, JS, iconos).

Abrir enlaces y archivos con los programas del sistema (navegador, visor de PDF, explorador).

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
import threading
import webbrowser
from pathlib import Path

log = logging.getLogger(__name__)


# ─── rutas ─────────────────────────────────────────────────────────────────────────────────────

CARPETA_TRADUCIDOS = "traducidos"
NOMBRE_LOG = "pylore.log"
NOMBRE_GLOSARIO = "glossary.csv"
NOMBRE_ENV = ".env"
NOMBRE_APP_CARPETA = "PyLore" if sys.platform.startswith("win") else "pylore"


NOMBRE_EN_MARCHA = "PyLore-en-marcha"  # el instalador (packaging/pylore.iss) lo busca por este nombre


def marcar_en_marcha() -> None:
    """En Windows, deja constancia de que PyLore está abierto: el instalador y el desinstalador piden
    cerrarlo antes de tocar sus archivos. Dura lo que el proceso."""
    if sys.platform.startswith("win"):
        import ctypes

        ctypes.windll.kernel32.CreateMutexW(None, False, NOMBRE_EN_MARCHA)


def es_windows() -> bool:
    return sys.platform.startswith("win")


def esta_empaquetado() -> bool:
    return bool(getattr(sys, "frozen", False))


def carpeta_app() -> Path:
    if esta_empaquetado():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def tiene_marca_portable(carpeta: Path) -> bool:
    """¿Lleva `portable.txt` el programa de esa carpeta? Va dentro de `_internal` (el zip portable de Windows la
    pone ahí, donde nadie la borra por error); las portables de la 0.7.0 la llevan junto al ejecutable."""
    return (carpeta / "_internal" / "portable.txt").is_file() or (carpeta / "portable.txt").is_file()


def es_portable() -> bool:
    """Desde el código, o con la marca `portable.txt` (la lleva el zip portable de Windows).
    Si en la carpeta del programa no se puede escribir («Archivos de programa»), se guarda en la carpeta del usuario."""
    if not esta_empaquetado():
        return True
    carpeta = carpeta_app()
    return tiene_marca_portable(carpeta) and _se_puede_escribir_en(carpeta)


def _se_puede_escribir_en(carpeta: Path) -> bool:
    prueba = carpeta / f".pylore-portable-{os.getpid()}-{threading.get_ident()}"
    try:
        prueba.write_bytes(b"")
        prueba.unlink()
        return True
    except OSError:
        return False


def carpeta_usuario_instalada() -> Path:
    """La carpeta de datos del usuario que usa PyLore instalado (exista o no)."""
    from platformdirs import user_data_dir

    return Path(user_data_dir(NOMBRE_APP_CARPETA, appauthor=False, roaming=False))


def biblioteca_instalada() -> Path:
    """Donde PyLore instalado guarda los PDF que se arrastran a la ventana."""
    from platformdirs import user_documents_dir

    return Path(user_documents_dir()) / "PyLore"


def carpeta_usuario() -> Path:
    ruta = carpeta_app() if es_portable() else carpeta_usuario_instalada()
    ruta.mkdir(parents=True, exist_ok=True)
    if ruta not in _MIGRADAS:
        _MIGRADAS.add(ruta)
        migrar_nombres_antiguos(ruta)
    return ruta


# Nombres de la versión 0.3.0-beta.2 y anteriores (en español) → nombres actuales. Al arrancar se
# renombran solos, y las rutas guardadas en la cola y el historial se corrigen, para que los
# trabajos a medias sigan donde estaban.
_MIGRADAS: set[Path] = set()
_USUARIO_ANTIGUO = {"datos": "data", "ventana": "window", "glosario.csv": "glossary.csv"}
_DATOS_ANTIGUOS = {"trabajos": "jobs", "ajustes.json": "settings.json", "cola.json": "queue.json",
                   "historial.json": "history.json", "consumo.json": "usage.json",
                   "credenciales.json": "credentials.json", "arranque.log": "startup.log"}
_TRABAJO_ANTIGUO = [("tramo", "chunk"), ("capitales_hechas", "dropcaps_done"), ("capitales_trad", "dropcaps_translated"),
                    ("capitales", "dropcaps"), ("tablas_hechas", "tables_done"), ("tablas_trad", "tables_translated"),
                    ("tablas", "tables"), ("firma.json", "signature.json"), ("parcial.pdf", "partial.pdf")]


def _nombre_nuevo_en_trabajo(nombre: str) -> str:
    for viejo, nuevo in _TRABAJO_ANTIGUO:
        if nombre.startswith(viejo):
            return nuevo + nombre[len(viejo):]
    return nombre


def _mover(origen: Path, destino: Path) -> bool:
    """Renombra `origen` a `destino`; si ya existe una carpeta con el nombre nuevo, mezcla el contenido."""
    try:
        if not destino.exists():
            origen.rename(destino)
            return True
        if origen.is_dir() and destino.is_dir():
            for hijo in list(origen.iterdir()):
                if not (destino / hijo.name).exists():
                    hijo.rename(destino / hijo.name)
            if not any(origen.iterdir()):
                origen.rmdir()
            return True
    except OSError as exc:
        log.warning("No se pudo renombrar %s → %s (%s).", origen, destino.name, exc)
    return False


def _corregir_rutas(valor, viejo: Path, nuevo: Path):
    """Cambia en la cola o el historial las rutas que apuntaban a la carpeta de datos antigua."""
    if isinstance(valor, dict):
        return {k: _corregir_rutas(v, viejo, nuevo) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_corregir_rutas(v, viejo, nuevo) for v in valor]
    if isinstance(valor, str) and valor:
        try:
            partes = Path(valor).relative_to(viejo).parts
        except ValueError:
            return valor
        partes = [_DATOS_ANTIGUOS.get(partes[0], partes[0]), *partes[1:]] if partes else []
        if len(partes) >= 3 and partes[0] == "jobs":
            partes[-1] = _nombre_nuevo_en_trabajo(partes[-1])
        return str(nuevo.joinpath(*partes))
    return valor


def migrar_nombres_antiguos(usuario: Path) -> None:
    import json

    datos_viejos, datos = usuario / "datos", usuario / "data"
    for viejo, nuevo in _USUARIO_ANTIGUO.items():
        if (usuario / viejo).exists():
            _mover(usuario / viejo, usuario / nuevo)
    if not datos.is_dir():
        return
    for viejo, nuevo in _DATOS_ANTIGUOS.items():
        if (datos / viejo).exists():
            _mover(datos / viejo, datos / nuevo)
            if viejo.endswith(".json") and viejo in ("cola.json", "historial.json") and (datos / nuevo).is_file():
                try:
                    contenido = json.loads((datos / nuevo).read_text(encoding="utf-8"))
                    corregido = _corregir_rutas(contenido, datos_viejos, datos)
                    if corregido != contenido:
                        (datos / nuevo).write_text(json.dumps(corregido, ensure_ascii=False, indent=2), encoding="utf-8")
                except (OSError, ValueError) as exc:
                    log.warning("No se pudieron corregir las rutas de %s (%s).", nuevo, exc)
    trabajos = datos / "jobs"
    if trabajos.is_dir():
        for carpeta in trabajos.iterdir():
            if carpeta.is_dir():
                for f in list(carpeta.iterdir()):
                    nombre = _nombre_nuevo_en_trabajo(f.name)
                    if nombre != f.name:
                        _mover(f, carpeta / nombre)


class ArchivoBloqueado(PermissionError):
    """El archivo de destino está abierto en otro programa que lo bloquea (Acrobat, en Windows)."""


def reemplazar(temporal: Path, destino: Path, intentos: int = 10, espera: float = 0.3) -> None:
    """Pone `temporal` en el lugar de `destino`. En Windows un lector de PDF, el antivirus o el indexador
    pueden tener el archivo abierto un momento: se reintenta unos segundos y, si sigue bloqueado, se
    borra el temporal y se lanza `ArchivoBloqueado`."""
    import time

    for i in range(intentos):
        try:
            temporal.replace(destino)
            return
        except PermissionError:
            if i + 1 == intentos:
                temporal.unlink(missing_ok=True)
                raise ArchivoBloqueado(f"{destino} está abierto en otro programa") from None
            time.sleep(espera)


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
    ruta = carpeta_usuario() / "data"
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def carpeta_trabajo(id_trabajo: str) -> Path:
    """Ficheros intermedios de un trabajo (tramos traducidos, PDF parcial para la vista previa)."""
    ruta = carpeta_datos() / "jobs" / id_trabajo
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def carpeta_biblioteca() -> Path:
    """Donde se guardan los PDF que se arrastran a la ventana."""
    ruta = carpeta_app() / "manuales" if es_portable() else biblioteca_instalada()
    ruta.mkdir(parents=True, exist_ok=True)
    return ruta


def ruta_log() -> Path:
    return carpeta_usuario() / NOMBRE_LOG


def ruta_glosario_usuario() -> Path:
    """Glosario editable por el usuario. La primera vez se copia el de ejemplo incluido."""
    destino = carpeta_usuario() / NOMBRE_GLOSARIO
    if not destino.exists():
        for origen in (carpeta_app() / NOMBRE_GLOSARIO, recurso("resources", NOMBRE_GLOSARIO)):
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
    from .i18n import DESTINOS, sufijo_archivo

    nombre = pdf.name.lower()
    # Las salidas van siempre a «traducidos/»; por nombre solo se reconocen las inequívocas.
    bilingues = tuple(f"{sufijo_archivo(i.codigo)}-bilingue.pdf" for i in DESTINOS)
    return nombre.endswith(("-es.pdf", ".preocr.pdf", "-mono.pdf", "-dual.pdf", *bilingues))


def configurar_cache_modelos() -> None:
    """Mantiene la caché de HuggingFace en la carpeta de usuario si nadie la ha fijado."""
    os.environ.setdefault("HF_HOME", str(carpeta_usuario() / ".cache" / "huggingface"))



# ─── sistema ───────────────────────────────────────────────────────────────────────────────────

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
