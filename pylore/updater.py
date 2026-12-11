"""Actualizar PyLore desde la propia aplicación, sin borrar nada ni volver a configurar.

Los ajustes, claves, glosario, historial y traducciones viven en la carpeta de usuario (o, en modo
portátil, en carpetas que el actualizador no toca), así que actualizar es solo cambiar el programa:

1. **Comprobar** (`comprobar`): pregunta a GitHub por la última versión publicada. A quien usa
   una versión estable solo se le ofrecen versiones estables; a quien usa una beta, también betas. No se
   envía ningún dato personal: solo la petición pública a la API de GitHub.
2. **Descargar** (`descargar`): el archivo de este sistema (`…-Windows-x64.zip` o `…-x86_64.AppImage`)
   y `SHA256SUMS.txt`, de la misma versión. Si la suma no coincide, no se instala nada.
3. **Instalar**:
   - Linux (`instalar_appimage`): la AppImage nueva sustituye a la que está abierta, con el mismo
     nombre (los accesos directos siguen valiendo). Linux permite cambiar el archivo de un programa
     en marcha: el que está abierto sigue funcionando hasta que se cierra.
   - Windows (`preparar_windows`): un programa no puede sobrescribirse mientras se ejecuta, así que
     se descomprime la versión nueva aparte y un pequeño script espera a que PyLore se cierre, copia
     los archivos nuevos encima (sin tocar los datos del modo portátil) y vuelve a abrirlo.
4. **Reiniciar** (`reiniciar`): se abre la versión nueva en cuanto se cierra esta.

Desde el código fuente no se instala nada: se avisa de la versión nueva con su enlace.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__, system
from .i18n import N_

log = logging.getLogger(__name__)

REPOSITORIO = "jorgegutisego95/PyLore"
API = f"https://api.github.com/repos/{REPOSITORIO}/releases"
PAGINA_VERSIONES = f"https://github.com/{REPOSITORIO}/releases/"
SUMAS = "SHA256SUMS.txt"
TAMANO_MAXIMO = 1_500_000_000  # bytes: nada de lo que se publica se acerca a esto
CADA_CUANTO = 6 * 3600  # segundos entre comprobaciones automáticas
_RE_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")
# Lo que PyLore escribe en su carpeta en modo portátil: el actualizador nunca lo copia ni lo borra.
DATOS_PORTATILES_CARPETAS = ("data", "datos", "window", "ventana", "manuales")
DATOS_PORTATILES_ARCHIVOS = ("portable.txt", ".env", "glossary.csv", "glosario.csv", "pylore.log", "pylore.log.*")


class ErrorActualizacion(Exception):
    """Mensaje para la interfaz (clave de traducción, como el resto de PyLore)."""


# ─── Versiones ────────────────────────────────────────────────────────────────────────────────
def clave_version(texto: str) -> tuple | None:
    """Clave para comparar versiones semánticas: 0.3.0-beta.2 < 0.3.0-beta.10 < 0.3.0 < 0.3.1."""
    m = _RE_VERSION.match(texto.strip())
    if not m:
        return None
    mayor, menor, parche, pre = int(m[1]), int(m[2]), int(m[3]), m[4]
    if pre is None:
        return (mayor, menor, parche, 1, ())
    partes = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return (mayor, menor, parche, 0, partes)


def es_beta(version: str) -> bool:
    return "-" in version


def es_mas_nueva(candidata: str, actual: str) -> bool:
    a, b = clave_version(candidata), clave_version(actual)
    return a is not None and b is not None and a > b


# ─── Plataforma ───────────────────────────────────────────────────────────────────────────────
def tipo_instalacion() -> str:
    """«appimage» (Linux empaquetado), «windows» (zip portátil) o «fuente» (sin empaquetar)."""
    if not system.esta_empaquetado():
        return "fuente"
    if sys.platform.startswith("win"):
        return "windows"
    if os.environ.get("APPIMAGE"):
        return "appimage"
    return "fuente"


def patron_archivo(tipo: str) -> re.Pattern | None:
    return {"windows": re.compile(r"^PyLore-.+-Windows-x64\.zip$"),
            "appimage": re.compile(r"^PyLore-.+-x86_64\.AppImage$")}.get(tipo)


# ─── Red ──────────────────────────────────────────────────────────────────────────────────────
def _contexto_ssl() -> ssl.SSLContext:
    """Certificados de `certifi` si está (lo está en los paquetes); si no, los del sistema."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return ssl.create_default_context()


def _abrir(url: str, timeout: float = 20.0):
    if not url.startswith(("https://api.github.com/", "https://github.com/", "https://objects.githubusercontent.com/",
                           "https://release-assets.githubusercontent.com/")):
        raise ErrorActualizacion(N_("Dirección de descarga no permitida."))
    peticion = urllib.request.Request(url, headers={"User-Agent": f"PyLore/{__version__}", "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(peticion, timeout=timeout, context=_contexto_ssl())  # noqa: S310 - solo https de GitHub


def _json(url: str):
    with _abrir(url) as r:
        return json.loads(r.read(5_000_000).decode("utf-8"))


@dataclass
class Novedad:
    version: str
    pagina: str  # página de la versión en GitHub (notas)
    beta: bool
    archivo: str = ""  # nombre del archivo para este sistema ("" si no lo hay o se ejecuta desde el código)
    url: str = ""
    tamano: int = 0
    url_sumas: str = ""

    def publico(self) -> dict:
        return {"version": self.version, "pagina": self.pagina, "beta": self.beta, "archivo": self.archivo,
                "tamano": self.tamano, "instalable": bool(self.url and self.url_sumas)}


def elegir_version(versiones: list[dict], actual: str, tipo: str) -> Novedad | None:
    """De la lista de la API de GitHub, la versión más nueva que se puede ofrecer (sin borradores; las
    beta solo a quien ya usa una beta)."""
    candidatas = []
    for v in versiones:
        etiqueta = str(v.get("tag_name") or "")
        if v.get("draft") or clave_version(etiqueta) is None:
            continue
        if (v.get("prerelease") or es_beta(etiqueta)) and not es_beta(actual):
            continue
        if es_mas_nueva(etiqueta, actual):
            candidatas.append(v)
    if not candidatas:
        return None
    v = max(candidatas, key=lambda x: clave_version(str(x["tag_name"])))
    version = str(v["tag_name"]).lstrip("v")
    pagina = str(v.get("html_url") or f"{PAGINA_VERSIONES}tag/{v['tag_name']}")
    if not pagina.startswith(PAGINA_VERSIONES):
        pagina = f"{PAGINA_VERSIONES}tag/{v['tag_name']}"
    nov = Novedad(version=version, pagina=pagina, beta=es_beta(version))
    patron = patron_archivo(tipo)
    for a in v.get("assets") or []:
        nombre = str(a.get("name") or "")
        if patron and patron.match(nombre):
            nov.archivo, nov.url, nov.tamano = nombre, str(a.get("browser_download_url") or ""), int(a.get("size") or 0)
        elif nombre == SUMAS:
            nov.url_sumas = str(a.get("browser_download_url") or "")
    return nov


def comprobar(actual: str = __version__, tipo: str | None = None) -> Novedad | None:
    """¿Hay una versión más nueva? None si no. Lanza ErrorActualizacion si no se puede saber."""
    try:
        versiones = _json(f"{API}?per_page=20")
    except ErrorActualizacion:
        raise
    except Exception as exc:  # noqa: BLE001 - sin conexión, GitHub caído, límite de la API…
        log.info("No se pudo comprobar si hay versión nueva: %s", exc)
        raise ErrorActualizacion(N_("No se pudo comprobar si hay una versión nueva (¿sin conexión?).")) from exc
    if not isinstance(versiones, list):
        raise ErrorActualizacion(N_("No se pudo comprobar si hay una versión nueva (¿sin conexión?)."))
    return elegir_version(versiones, actual, tipo or tipo_instalacion())


# ─── Descarga y verificación ──────────────────────────────────────────────────────────────────
def leer_sumas(texto: str) -> dict[str, str]:
    """`SHA256SUMS.txt` (formato de `sha256sum`: «<hex>  <archivo>» o «<hex> *<archivo>»)."""
    sumas = {}
    for linea in texto.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", linea)
        if m:
            sumas[Path(m[2]).name] = m[1].lower()
    return sumas


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for trozo in iter(lambda: f.read(1 << 20), b""):
            h.update(trozo)
    return h.hexdigest()


def descargar(nov: Novedad, carpeta: Path, progreso: Callable[[int, int], None] | None = None,
              parar: threading.Event | None = None) -> Path:
    """Descarga el archivo de la versión a `carpeta` y comprueba su SHA-256. Devuelve su ruta."""
    if not nov.url or not nov.url_sumas:
        raise ErrorActualizacion(N_("Esta versión no se puede instalar desde PyLore: descárgala desde su página."))
    with _abrir(nov.url_sumas) as r:
        esperada = leer_sumas(r.read(1_000_000).decode("utf-8", "replace")).get(nov.archivo)
    if not esperada:
        raise ErrorActualizacion(N_("La versión publicada no trae la suma de comprobación de su archivo: no se instala."))
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / nov.archivo
    parcial = carpeta / (nov.archivo + ".part")
    hecho, total = 0, nov.tamano
    try:
        with _abrir(nov.url, timeout=60) as r, parcial.open("wb") as f:
            total = int(r.headers.get("Content-Length") or total or 0)
            while True:
                if parar is not None and parar.is_set():
                    raise ErrorActualizacion(N_("Descarga cancelada."))
                trozo = r.read(1 << 20)
                if not trozo:
                    break
                hecho += len(trozo)
                if hecho > TAMANO_MAXIMO:
                    raise ErrorActualizacion(N_("La descarga es demasiado grande: se cancela."))
                f.write(trozo)
                if progreso:
                    progreso(hecho, total)
        if total and hecho != total:
            raise ErrorActualizacion(N_("La descarga se cortó antes de terminar. Inténtalo de nuevo."))
        if sha256(parcial) != esperada:
            raise ErrorActualizacion(N_("El archivo descargado no coincide con la suma publicada: no se instala."))
        os.replace(parcial, destino)
        return destino
    except ErrorActualizacion:
        parcial.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001
        parcial.unlink(missing_ok=True)
        log.warning("Fallo al descargar la actualización: %s", exc)
        raise ErrorActualizacion(N_("La descarga se cortó antes de terminar. Inténtalo de nuevo.")) from exc


# ─── Instalación ──────────────────────────────────────────────────────────────────────────────
def se_puede_escribir(carpeta: Path) -> bool:
    prueba = carpeta / f".pylore-escritura-{os.getpid()}"
    try:
        prueba.write_bytes(b"")
        prueba.unlink()
        return True
    except OSError:
        return False


def instalar_appimage(nueva: Path, actual: Path) -> Path:
    """Pone la AppImage nueva en lugar de `actual` (mismo nombre y permisos de ejecución)."""
    if not actual.is_file():
        raise ErrorActualizacion(N_("No se encuentra la AppImage que está abierta."))
    if not se_puede_escribir(actual.parent):
        raise ErrorActualizacion(N_("No se puede escribir en la carpeta del programa: descarga la versión nueva desde su página."))
    temporal = actual.with_name(f".{actual.name}.nueva")
    shutil.copyfile(nueva, temporal)
    os.chmod(temporal, 0o755)
    os.replace(temporal, actual)  # atómico: o queda la vieja o la nueva, nunca media
    nueva.unlink(missing_ok=True)
    log.info("AppImage actualizada en %s.", actual)
    return actual


def extraer_zip(zip_ruta: Path, destino: Path) -> Path:
    """Descomprime el zip de Windows (con la carpeta «PyLore» dentro) y devuelve esa carpeta. Rechaza
    rutas que salgan de `destino`."""
    shutil.rmtree(destino, ignore_errors=True)
    destino.mkdir(parents=True)
    base = destino.resolve()
    with zipfile.ZipFile(zip_ruta) as z:
        for nombre in z.namelist():
            final = (destino / nombre).resolve()
            if final != base and base not in final.parents:
                raise ErrorActualizacion(N_("El archivo descargado no es válido."))
        z.extractall(destino)
    carpeta = destino / "PyLore"
    if not (carpeta / "PyLore.exe").is_file():
        raise ErrorActualizacion(N_("El archivo descargado no es válido."))
    return carpeta


def script_windows(nueva: Path, app: Path, pid: int, registro: Path) -> str:
    """Script de cmd que espera a que se cierre PyLore (su PID), copia la versión nueva encima de la
    carpeta del programa sin tocar los datos del modo portátil, y vuelve a abrirlo. `robocopy /MIR`
    deja la carpeta igual que la nueva (también borra archivos que ya no existen), salvo lo excluido.
    Códigos de robocopy: 0-7 bien, 8 o más error."""
    carpetas = " ".join(f'"{c}"' for c in DATOS_PORTATILES_CARPETAS)
    archivos = " ".join(f'"{a}"' for a in DATOS_PORTATILES_ARCHIVOS)
    return "\r\n".join([
        "@echo off",
        "chcp 65001 >nul",
        "set ESPERAS=0",
        ":esperar",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 (",
        "  set /a ESPERAS+=1",
        "  if %ESPERAS% GEQ 120 goto fallo",
        "  timeout /t 1 /nobreak >nul",
        "  goto esperar",
        ")",
        f'robocopy "{nueva}" "{app}" /MIR /R:10 /W:1 /NFL /NDL /NJH /NJS /NP /XD {carpetas} /XF {archivos} > "{registro}" 2>&1',
        "if errorlevel 8 goto fallo",
        f'start "" "{app}\\PyLore.exe"',
        f'rmdir /S /Q "{nueva}"',
        "exit /b 0",
        ":fallo",
        f'echo No se pudo actualizar PyLore. >> "{registro}"',
        f'start "" "{app}\\PyLore.exe"',
        "exit /b 1",
        "",
    ])


def preparar_windows(zip_ruta: Path, app: Path, trabajo: Path, pid: int) -> Path:
    """Descomprime la versión nueva en `trabajo` y escribe el script que la instalará al cerrar."""
    if not se_puede_escribir(app):
        raise ErrorActualizacion(N_("No se puede escribir en la carpeta del programa: descarga la versión nueva desde su página."))
    nueva = extraer_zip(zip_ruta, trabajo / "new")
    zip_ruta.unlink(missing_ok=True)
    script = trabajo / "install.cmd"
    script.write_text(script_windows(nueva, app, pid, trabajo / "install.log"), encoding="utf-8")
    return script


def _sin_entorno_appimage() -> dict:
    """Entorno para abrir otra AppImage desde esta, sin las variables de la que está en marcha."""
    entorno = dict(os.environ)
    for v in ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH"):
        entorno.pop(v, None)
    return entorno


def reiniciar(tipo: str, instalada: Path | None, script: Path | None) -> None:
    """Deja preparado que la versión nueva se abra en cuanto esta se cierre (lo cierra quien llama)."""
    pid = os.getpid()
    if tipo == "windows" and script is not None:
        banderas = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        subprocess.Popen(["cmd", "/c", str(script)], creationflags=banderas, close_fds=True)  # noqa: S603,S607
    elif tipo == "appimage" and instalada is not None:
        espera = 'i=0; while kill -0 "$1" 2>/dev/null && [ $i -lt 240 ]; do sleep 0.5; i=$((i+1)); done; exec "$2"'
        subprocess.Popen(["/bin/sh", "-c", espera, "sh", str(pid), str(instalada)],  # noqa: S603
                         start_new_session=True, env=_sin_entorno_appimage(), close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        raise ErrorActualizacion(N_("No hay ninguna actualización lista para instalar."))


# ─── Estado para la interfaz ──────────────────────────────────────────────────────────────────
@dataclass
class EstadoActualizacion:
    """Lo que ve la interfaz. `fase`: «nada», «comprobando», «disponible», «descargando», «lista»
    (instalada, falta reiniciar) o «error»."""

    fase: str = "nada"
    novedad: dict | None = None
    progreso: float = 0.0
    mensaje: str = ""
    comprobado: float = 0.0
    tipo: str = field(default_factory=tipo_instalacion)


class Actualizador:
    """Comprobación, descarga e instalación en segundo plano (una cosa a la vez)."""

    def __init__(self, tipo: str | None = None, carpeta_trabajo: Path | None = None) -> None:
        self.estado = EstadoActualizacion(tipo=tipo or tipo_instalacion())
        self._lock = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._novedad: Novedad | None = None
        self._instalada: Path | None = None
        self._script: Path | None = None
        self._carpeta = carpeta_trabajo

    def carpeta(self) -> Path:
        return self._carpeta or (system.carpeta_datos() / "update")

    def limpiar_restos(self) -> None:
        """Al arrancar: borra lo que quedó de una actualización anterior (script, registro, descargas)."""
        with self._lock:
            if self.estado.fase in ("descargando", "lista"):
                return
        registro = self.carpeta() / "install.log"
        if registro.is_file() and "No se pudo" in registro.read_text(encoding="utf-8", errors="replace"):
            log.warning("La última actualización falló; registro de robocopy:\n%s", registro.read_text(encoding="utf-8", errors="replace")[-4000:])
        shutil.rmtree(self.carpeta(), ignore_errors=True)

    def publico(self) -> dict:
        with self._lock:
            return self.publico_sin_lock()

    def _ocupado(self) -> bool:
        return self._hilo is not None and self._hilo.is_alive()

    def comprobar(self, forzar: bool = False, esperar: bool = False) -> dict:
        with self._lock:
            reciente = time.time() - self.estado.comprobado < CADA_CUANTO
            if self._ocupado() or self.estado.fase in ("descargando", "lista") or (reciente and not forzar):
                return self.publico_sin_lock()
            self.estado.fase, self.estado.mensaje = "comprobando", ""
            self._hilo = threading.Thread(target=self._comprobar, name="comprobar-actualizacion", daemon=True)
            self._hilo.start()
            hilo = self._hilo
        if esperar:
            hilo.join(30)
        return self.publico()

    def publico_sin_lock(self) -> dict:
        e = self.estado
        return {"fase": e.fase, "novedad": e.novedad, "progreso": round(e.progreso, 3), "mensaje": e.mensaje,
                "tipo": e.tipo, "version_actual": __version__}

    def _comprobar(self) -> None:
        try:
            nov = comprobar(tipo=self.estado.tipo)
            with self._lock:
                self._novedad = nov
                self.estado.novedad = nov.publico() if nov else None
                self.estado.fase = "disponible" if nov else "nada"
                self.estado.comprobado = time.time()
        except ErrorActualizacion as exc:
            with self._lock:
                self.estado.fase, self.estado.mensaje = "error", str(exc)
                self.estado.comprobado = time.time()

    def instalar(self) -> dict:
        with self._lock:
            if self._ocupado():
                return self.publico_sin_lock()
            if self._novedad is None or self.estado.fase not in ("disponible", "error"):
                raise ErrorActualizacion(N_("No hay ninguna versión nueva que instalar."))
            if self.estado.tipo == "fuente":
                raise ErrorActualizacion(N_("Desde el código fuente, actualiza con git o descarga la versión nueva desde su página."))
            self.estado.fase, self.estado.progreso, self.estado.mensaje = "descargando", 0.0, ""
            self._hilo = threading.Thread(target=self._instalar, name="instalar-actualizacion", daemon=True)
            self._hilo.start()
        return self.publico()

    def _avance(self, hecho: int, total: int) -> None:
        with self._lock:
            self.estado.progreso = hecho / total if total else 0.0

    def _instalar(self) -> None:
        try:
            trabajo = self.carpeta()
            shutil.rmtree(trabajo, ignore_errors=True)
            descargado = descargar(self._novedad, trabajo, self._avance)
            if self.estado.tipo == "appimage":
                self._instalada = instalar_appimage(descargado, Path(os.environ["APPIMAGE"]))
            else:
                self._script = preparar_windows(descargado, system.carpeta_app(), trabajo, os.getpid())
            with self._lock:
                self.estado.fase, self.estado.progreso = "lista", 1.0
        except ErrorActualizacion as exc:
            with self._lock:
                self.estado.fase, self.estado.mensaje = "error", str(exc)
        except Exception:  # noqa: BLE001
            log.exception("Error instalando la actualización")
            with self._lock:
                self.estado.fase, self.estado.mensaje = "error", N_("No se pudo instalar la actualización. Los detalles están en el registro.")

    def reiniciar(self) -> None:
        with self._lock:
            if self.estado.fase != "lista":
                raise ErrorActualizacion(N_("No hay ninguna actualización lista para instalar."))
        reiniciar(self.estado.tipo, self._instalada, self._script)
