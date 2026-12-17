"""Actualizar PyLore desde la propia aplicación, sin borrar nada ni volver a configurar.

Los ajustes, claves, glosario, historial y traducciones viven en la carpeta de usuario (o, en modo
portátil, en carpetas que el actualizador no toca), así que actualizar es solo cambiar el programa:

1. **Comprobar** (`comprobar`): pregunta a GitHub por la última versión publicada. A quien usa
   una versión estable solo se le ofrecen versiones estables; a quien usa una beta, también betas. No se
   envía ningún dato personal: solo la petición pública a la API de GitHub.
2. **Descargar** (`descargar`): el archivo de esta copia (`…-Windows-x64.zip` si es la portable,
   `…-Windows-x64-Setup.exe` si se instaló, `…-x86_64.AppImage` o `…-macOS-arm64.zip`) y `SHA256SUMS.txt`, de la misma versión. Si la suma no coincide, no se instala nada.
   En la portable de Windows y en macOS se descomprime en ese mismo paso (`preparar_instalacion`): la actualización solo se
   ofrece cuando está lista, y aceptarla la instala al instante.
3. **Instalar**:
   - Linux (`instalar_appimage`): la AppImage nueva sustituye a la que está abierta, con el mismo
     nombre (los accesos directos siguen valiendo). Linux permite cambiar el archivo de un programa
     en marcha: el que está abierto sigue funcionando hasta que se cierra.
   - Windows portable (`lanzar_windows`): un programa no puede sobrescribirse mientras se ejecuta, así que
     la versión nueva, ya descomprimida aparte, la copia un script que, en una consola visible, espera a que PyLore
     se cierre, copia los archivos nuevos encima (sin borrar nada fuera de `_internal`, la carpeta
     propia del programa) y vuelve a abrirlo.
   - Windows instalado (`lanzar_instalador`): el mismo tipo de script espera a que PyLore se cierre,
     pasa el instalador nuevo en silencio sobre la carpeta instalada y vuelve a abrirlo.
   - macOS (`lanzar_macos`): con `PyLore.app` ya descomprimida aparte (con `ditto`), un script espera a
     que PyLore se cierre, cambia la aplicación vieja por la nueva (si falla, deja la vieja) y la abre.
4. La descarga queda **pendiente** hasta que se acepta («Sí») o, con «Más tarde», hasta el
   siguiente arranque (`instalar_al_arrancar`).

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
import stat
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
def app_macos() -> Path | None:
    """La aplicación «PyLore.app» en la que se está ejecutando (…/PyLore.app/Contents/MacOS/PyLore), o None."""
    ejecutable = Path(sys.executable).resolve()
    contenidos = ejecutable.parent.parent
    if ejecutable.parent.name == "MacOS" and contenidos.name == "Contents" and contenidos.parent.suffix == ".app":
        return contenidos.parent
    return None


def tipo_instalacion() -> str:
    """«appimage» (Linux empaquetado), «windows» (zip portable), «windows-instalado» (con el instalador),
    «macos» (PyLore.app) o «fuente» (sin empaquetar)."""
    if not system.esta_empaquetado():
        return "fuente"
    if sys.platform.startswith("win"):
        # El desinstalador solo existe en la copia que puso el instalador.
        return "windows-instalado" if (system.carpeta_app() / "unins000.exe").is_file() else "windows"
    if sys.platform == "darwin":
        return "macos" if app_macos() is not None else "fuente"
    if os.environ.get("APPIMAGE"):
        return "appimage"
    return "fuente"


def patron_archivo(tipo: str) -> re.Pattern | None:
    return {"windows": re.compile(r"^PyLore-.+-Windows-x64\.zip$"),
            "windows-instalado": re.compile(r"^PyLore-.+-Windows-x64-Setup\.exe$"),
            "appimage": re.compile(r"^PyLore-.+-x86_64\.AppImage$"),
            "macos": re.compile(r"^PyLore-.+-macOS-arm64\.zip$")}.get(tipo)


# ─── Red ──────────────────────────────────────────────────────────────────────────────────────
def _contexto_ssl() -> ssl.SSLContext:
    """Certificados de `certifi` si está (lo está en los paquetes); si no, los del sistema."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return ssl.create_default_context()


PERMITIDAS = ("https://api.github.com/", f"https://github.com/{REPOSITORIO}/releases/download/",
              "https://objects.githubusercontent.com/", "https://release-assets.githubusercontent.com/")


class _SoloGitHub(urllib.request.HTTPRedirectHandler):
    """Las descargas de GitHub redirigen a su almacenamiento: cada salto se comprueba también."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(PERMITIDAS):
            raise ErrorActualizacion(N_("Dirección de descarga no permitida."))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _abrir(url: str, timeout: float = 20.0):
    if not url.startswith(PERMITIDAS):
        raise ErrorActualizacion(N_("Dirección de descarga no permitida."))
    peticion = urllib.request.Request(url, headers={"User-Agent": f"PyLore/{__version__}", "Accept": "application/vnd.github+json"})
    abridor = urllib.request.build_opener(_SoloGitHub, urllib.request.HTTPSHandler(context=_contexto_ssl()))
    return abridor.open(peticion, timeout=timeout)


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
# La descarga queda «pendiente» en la carpeta de trabajo (`data/update/`) con `pending.json`. Se instala
# al pulsar «Sí» o, si se eligió «Más tarde», en el siguiente arranque, antes de abrir la ventana.
PENDIENTE = "pending.json"


def se_puede_escribir(carpeta: Path) -> bool:
    prueba = carpeta / f".pylore-escritura-{os.getpid()}"
    try:
        prueba.write_bytes(b"")
        prueba.unlink()
        return True
    except OSError:
        return False


def guardar_pendiente(carpeta: Path, version: str, archivo: Path, preparada: Path | None = None) -> None:
    """Apunta la actualización lista para instalar: el archivo descargado (con su suma) o, si ya se ha
    descomprimido (`preparada`), esa carpeta. Se escribe al final, así que nada a medias queda pendiente."""
    datos: dict = {"version": version, "archivo": archivo.name}
    if preparada is None:
        datos["sha256"] = sha256(archivo)
    else:
        datos["preparada"] = preparada.relative_to(carpeta).as_posix()
    (carpeta / PENDIENTE).write_text(json.dumps(datos), encoding="utf-8")


def leer_pendiente(carpeta: Path) -> dict | None:
    """La actualización descargada y comprobada que espera a instalarse, o None (si falta el archivo o
    no coincide su suma: un archivo dañado nunca se instala)."""
    try:
        datos = json.loads((carpeta / PENDIENTE).read_text(encoding="utf-8"))
        archivo = carpeta / Path(str(datos["archivo"])).name
        if clave_version(str(datos["version"])) is None:
            return None
        if "preparada" in datos:
            preparada = (carpeta / str(datos["preparada"])).resolve()
            if carpeta.resolve() not in preparada.parents or not _preparada_valida(preparada):
                return None
            return {"version": str(datos["version"]), "archivo": archivo, "preparada": preparada}
        if not archivo.is_file() or sha256(archivo) != datos["sha256"]:
            return None
        return {"version": str(datos["version"]), "archivo": archivo, "preparada": None}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def entorno_limpio() -> dict:
    """Entorno para abrir la versión nueva desde esta. Sin las variables internas de PyInstaller (con
    ellas, el `PyLore.exe` nuevo se cree «hijo» del viejo y no arranca) ni las de la AppImage."""
    entorno = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI_", "_MEIPASS"))}
    for v in ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH"):
        entorno.pop(v, None)
    entorno["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return entorno


def instalar_appimage(nueva: Path, actual: Path) -> Path:
    """Pone la AppImage nueva en lugar de `actual` (mismo nombre y permisos de ejecución)."""
    if not actual.is_file():
        raise ErrorActualizacion(N_("No se encuentra la AppImage que está abierta."))
    if not se_puede_escribir(actual.parent):
        raise ErrorActualizacion(N_("No se puede escribir en la carpeta del programa: descarga la versión nueva desde su página."))
    import tempfile

    descriptor, ruta_temporal = tempfile.mkstemp(dir=actual.parent, prefix=f".{actual.name}.")  # no sigue enlaces
    temporal = Path(ruta_temporal)
    try:
        with os.fdopen(descriptor, "wb") as destino, nueva.open("rb") as origen:
            shutil.copyfileobj(origen, destino)
        os.chmod(temporal, 0o755)
        os.replace(temporal, actual)  # atómico: o queda la vieja o la nueva, nunca media
    except BaseException:
        temporal.unlink(missing_ok=True)
        raise
    nueva.unlink(missing_ok=True)
    log.info("AppImage actualizada en %s.", actual)
    return actual


def extraer_zip(zip_ruta: Path, destino: Path, progreso: Callable[[int, int], None] | None = None) -> Path:
    """Descomprime el zip de Windows (con la carpeta «PyLore» dentro) y devuelve esa carpeta. Rechaza
    rutas que salgan de `destino`."""
    shutil.rmtree(destino, ignore_errors=True)
    destino.mkdir(parents=True)
    base = destino.resolve()
    with zipfile.ZipFile(zip_ruta) as z:
        miembros = z.infolist()
        for info in miembros:
            final = (destino / info.filename).resolve()
            if final != base and base not in final.parents:
                raise ErrorActualizacion(N_("El archivo descargado no es válido."))
        for i, info in enumerate(miembros, 1):
            z.extract(info, destino)
            if progreso:
                progreso(i, len(miembros))
    carpeta = destino / "PyLore"
    # `_internal` es la carpeta de PyInstaller: la única que el script sincroniza borrando lo que sobra.
    if not (carpeta / "PyLore.exe").is_file() or not (carpeta / "_internal").is_dir():
        raise ErrorActualizacion(N_("El archivo descargado no es válido."))
    return carpeta


def _esperar_cierre(pid: int, version: str, destino: str) -> list[str]:
    """Principio común de los dos scripts de Windows: avisa, espera (hasta 3 minutos) a que se cierre el
    proceso `pid` y salta a la etiqueta `destino`; si no se cierra, a `:ocupado`."""
    sistema = r"%SystemRoot%\System32"
    return [
        "@echo off",
        "setlocal DisableDelayedExpansion",
        f"{sistema}\\chcp.com 65001 >nul",
        "title PyLore",
        "set PYINSTALLER_RESET_ENVIRONMENT=1",
        "echo.",
        f"echo   PyLore se está actualizando a la versión {version}.",
        "echo   Se abrirá en cuanto acabe la actualización. No cierres esta ventana.",
        "echo.",
        "set /a ESPERAS=0",
        ":esperar",
        f'{sistema}\\tasklist.exe /FI "PID eq {pid}" /NH 2>nul | {sistema}\\find.exe " {pid} " >nul',
        f"if errorlevel 1 goto {destino}",
        "set /a ESPERAS+=1",
        "if %ESPERAS% GEQ 180 goto ocupado",
        f"{sistema}\\ping.exe -n 2 127.0.0.1 >nul",
        "goto esperar",
    ]


def script_instalador(pid: int, version: str) -> str:
    """Script de cmd de la copia instalada: espera a que se cierre PyLore, pasa el instalador nuevo (en
    silencio, sobre la misma carpeta) y vuelve a abrirlo. Las rutas van por variables de entorno
    (PYLORE_SETUP, PYLORE_APP, PYLORE_LOG), como en `script_windows`."""
    sistema = r"%SystemRoot%\System32"
    return "\r\n".join(_esperar_cierre(pid, version, "instalar") + [
        ":instalar",
        "echo   Instalando la versión nueva...",
        '"%PYLORE_SETUP%" /SILENT /SUPPRESSMSGBOXES /NORESTART /DIR="%PYLORE_APP%" /LOG="%PYLORE_LOG%.setup"',
        "if errorlevel 1 goto fallo",
        "echo   Listo. Abriendo PyLore...",
        'start "" "%PYLORE_APP%\\PyLore.exe"',
        f"{sistema}\\ping.exe -n 3 127.0.0.1 >nul",
        "exit /b 0",
        ":ocupado",
        'echo PyLore no se cerró a tiempo: no se ha instalado nada. >> "%PYLORE_LOG%"',
        "echo   PyLore no se ha cerrado: la actualización se ha cancelado sin tocar nada.",
        f"{sistema}\\ping.exe -n 10 127.0.0.1 >nul",
        "exit /b 1",
        ":fallo",
        'echo No se pudo actualizar PyLore. >> "%PYLORE_LOG%"',
        "echo.",
        "echo   No se pudo completar la actualización. PyLore se abrirá de nuevo.",
        'echo   Detalles: "%PYLORE_LOG%.setup"',
        'start "" "%PYLORE_APP%\\PyLore.exe"',
        f"{sistema}\\ping.exe -n 10 127.0.0.1 >nul",
        "exit /b 1",
        "",
    ])


def script_windows(pid: int, version: str) -> str:
    """Script de cmd (siempre el mismo) que se abre en una consola visible: avisa de lo que hace,
    espera a que se cierre PyLore, copia la versión nueva y vuelve a abrirlo.

    - Las rutas llegan por variables de entorno (PYLORE_NUEVA, PYLORE_APP, PYLORE_LOG): escritas en el
      script, un «%» en el nombre de una carpeta («50% dto») las cambiaría por otras.
    - Solo se sincroniza del todo (`/MIR`, que borra lo que sobra) la carpeta `_internal`, que es solo
      de PyLore. Lo de arriba se copia SIN borrar nada: si alguien guarda sus PDF o sus traducciones
      junto a `PyLore.exe`, no se pierden.
    - La espera usa `ping`, que funciona con o sin consola (`timeout` falla sin ella). Si PyLore no se
      cierra en 3 minutos, no se copia nada (una copia a medias dejaría el programa roto).
    - `robocopy` reintenta los archivos aún bloqueados (los procesos de Qt tardan en cerrarse).
      Códigos: 0-7 bien, 8 o más, error. Los programas se llaman con su ruta completa.
    - El `PyLore.exe` nuevo se abre con `PYINSTALLER_RESET_ENVIRONMENT=1` (ver `entorno_limpio`)."""
    sistema = r"%SystemRoot%\System32"
    return "\r\n".join(_esperar_cierre(pid, version, "copiar") + [
        ":copiar",
        "echo   Copiando la versión nueva...",
        f'{sistema}\\robocopy.exe "%PYLORE_NUEVA%\\_internal" "%PYLORE_APP%\\_internal" /MIR /R:60 /W:2 /NFL /NDL /NJH /NJS /NP /LOG:"%PYLORE_LOG%"',
        "if errorlevel 8 goto fallo",
        f'{sistema}\\robocopy.exe "%PYLORE_NUEVA%" "%PYLORE_APP%" /XD "%PYLORE_NUEVA%\\_internal" /R:60 /W:2 /NFL /NDL /NJH /NJS /NP /LOG+:"%PYLORE_LOG%"',
        "if errorlevel 8 goto fallo",
        'rmdir /S /Q "%PYLORE_NUEVA%" >nul 2>&1',
        "echo   Listo. Abriendo PyLore...",
        'start "" "%PYLORE_APP%\\PyLore.exe"',
        f"{sistema}\\ping.exe -n 3 127.0.0.1 >nul",
        "exit /b 0",
        ":ocupado",
        'echo PyLore no se cerró a tiempo: no se ha copiado nada. >> "%PYLORE_LOG%"',
        "echo   PyLore no se ha cerrado: la actualización se ha cancelado sin tocar nada.",
        f"{sistema}\\ping.exe -n 10 127.0.0.1 >nul",
        "exit /b 1",
        ":fallo",
        'echo No se pudo actualizar PyLore. >> "%PYLORE_LOG%"',
        "echo.",
        "echo   No se pudo completar la actualización. PyLore se abrirá con la versión anterior.",
        'echo   Detalles: "%PYLORE_LOG%"',
        'start "" "%PYLORE_APP%\\PyLore.exe"',
        f"{sistema}\\ping.exe -n 10 127.0.0.1 >nul",
        "exit /b 1",
        "",
    ])


def _preparada_valida(carpeta: Path) -> bool:
    """¿Es una versión descomprimida completa? (`PyLore.exe` con su `_internal`, o `PyLore.app`)."""
    if carpeta.name == "PyLore.app":
        return (carpeta / "Contents" / "MacOS" / "PyLore").is_file()
    return (carpeta / "PyLore.exe").is_file() and (carpeta / "_internal").is_dir()


def preparar_instalacion(tipo: str, archivo: Path, trabajo: Path,
                         progreso: Callable[[int, int], None] | None = None) -> Path | None:
    """Tras descargar y comprobar la suma: descomprime la versión nueva en `trabajo/new` (Windows y macOS)
    y borra el zip. Devuelve la carpeta lista para instalar, o None si no hace falta (AppImage e
    instalador de Windows)."""
    if tipo == "windows":
        nueva = extraer_zip(archivo, trabajo / "new", progreso)
    elif tipo == "macos":
        nueva = extraer_app(archivo, trabajo / "new")
    else:
        return None
    archivo.unlink(missing_ok=True)
    return nueva


def lanzar_windows(nueva: Path, app: Path, trabajo: Path, pid: int, version: str) -> Path:
    """Abre (en una consola visible) el script que copia la versión nueva, ya descomprimida en `nueva`,
    en cuanto el proceso `pid` se cierre. Devuelve la ruta del script."""
    rutas = {"PYLORE_NUEVA": str(nueva).rstrip("\\/")}  # «D:\» acabaría en «"D:\"», que robocopy lee mal
    return _lanzar_script(script_windows(pid, version), rutas, app, trabajo, version)


def lanzar_instalador(instalador: Path, app: Path, trabajo: Path, pid: int, version: str) -> Path:
    """Abre (en una consola visible) el script que pasa el instalador nuevo en cuanto el proceso `pid`
    se cierre. Devuelve la ruta del script."""
    return _lanzar_script(script_instalador(pid, version), {"PYLORE_SETUP": str(instalador)}, app, trabajo, version)


def _lanzar_script(texto: str, rutas: dict[str, str], app: Path, trabajo: Path, version: str) -> Path:
    if not se_puede_escribir(app):
        raise ErrorActualizacion(N_("No se puede escribir en la carpeta del programa: descarga la versión nueva desde su página."))
    script = trabajo / "install.cmd"
    # cmd lee el script en la página de códigos de la consola: chcp 65001 (UTF-8) va al principio.
    script.write_text(texto, encoding="utf-8")
    entorno = entorno_limpio() | rutas | {
        "PYLORE_APP": str(app).rstrip("\\/"),
        "PYLORE_LOG": str(trabajo / "install.log"),
    }
    (trabajo / PENDIENTE).unlink(missing_ok=True)  # si algo falla, no se reintenta en cada arranque
    consola_nueva, grupo_nuevo = 0x00000010, 0x00000200  # CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP
    sistema = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    subprocess.Popen([str(sistema / "System32" / "cmd.exe"), "/c", str(script)],  # noqa: S603
                     creationflags=consola_nueva | grupo_nuevo, close_fds=True, env=entorno, cwd=str(sistema))
    log.info("Actualización a %s: script lanzado (%s).", version, script)
    return script


def lanzar_appimage(nueva: Path, actual: Path, pid: int) -> Path:
    """Sustituye la AppImage (Linux permite cambiar el archivo de un programa en marcha) y deja
    preparado que la nueva se abra en cuanto se cierre el proceso `pid`."""
    instalada = instalar_appimage(nueva, actual)
    espera = 'i=0; while kill -0 "$1" 2>/dev/null && [ $i -lt 240 ]; do sleep 0.5; i=$((i+1)); done; exec "$2"'
    subprocess.Popen(["/bin/sh", "-c", espera, "sh", str(pid), str(instalada)],  # noqa: S603
                     start_new_session=True, env=entorno_limpio(), close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return instalada


def extraer_app(zip_ruta: Path, destino: Path) -> Path:
    """Descomprime el zip de macOS (con «PyLore.app» dentro) y devuelve la aplicación. Se usa `ditto`,
    la herramienta de Apple: conserva los enlaces simbólicos de los frameworks de Qt, que `zipfile`
    convertiría en copias rotas. Rechaza rutas que salgan de `destino` y enlaces que apunten fuera de
    la aplicación (o con algo dentro), que `ditto` podría seguir al descomprimir."""
    shutil.rmtree(destino, ignore_errors=True)
    destino.mkdir(parents=True)
    base = destino.resolve()
    app = base / "PyLore.app"

    def dentro(ruta: Path, raiz: Path) -> bool:
        return ruta == raiz or raiz in ruta.parents

    with zipfile.ZipFile(zip_ruta) as z:
        enlaces = []
        for info in z.infolist():
            if not dentro((base / info.filename).resolve(), base):
                raise ErrorActualizacion(N_("El archivo descargado no es válido."))
            if stat.S_ISLNK(info.external_attr >> 16):
                objetivo = z.read(info).decode("utf-8", "replace")
                final = Path(os.path.normpath(base / info.filename.rstrip("/") / ".." / objetivo))
                if os.path.isabs(objetivo) or not dentro(final, app):
                    raise ErrorActualizacion(N_("El archivo descargado no es válido."))
                enlaces.append(info.filename.rstrip("/") + "/")
        if any(info.filename.startswith(e) for e in enlaces for info in z.infolist()):
            raise ErrorActualizacion(N_("El archivo descargado no es válido."))
    subprocess.run(["/usr/bin/ditto", "-x", "-k", str(zip_ruta), str(destino)], check=True,  # noqa: S603
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ejecutable = app / "Contents" / "MacOS" / "PyLore"
    if any(r.is_symlink() for r in (app, app / "Contents", ejecutable.parent, ejecutable)) or not ejecutable.is_file():
        raise ErrorActualizacion(N_("El archivo descargado no es válido."))
    return destino / "PyLore.app"


# Argumentos: $1 PID de PyLore, $2 PyLore.app nueva, $3 PyLore.app instalada, $4 registro. Espera a que
# PyLore se cierre (si no se cierra, no toca nada), cambia la aplicación vieja por la nueva (si falla,
# deja la vieja como estaba) y abre la que quede.
SCRIPT_MACOS = """#!/bin/sh
exec >>"$4" 2>&1
echo "PyLore se está actualizando; se abrirá en cuanto acabe la actualización."
i=0
while /bin/kill -0 "$1" 2>/dev/null; do
  i=$((i+1))
  if [ $i -gt 240 ]; then echo "PyLore no se cerró: no se instala la actualización."; exit 1; fi
  /bin/sleep 0.5
done
viejo="$3.anterior"
/bin/rm -rf "$viejo"
if /bin/mv "$3" "$viejo"; then
  if /bin/mv "$2" "$3"; then
    /bin/rm -rf "$viejo"
    /usr/bin/xattr -dr com.apple.quarantine "$3" 2>/dev/null
    echo "Actualización instalada."
  else
    /bin/rm -rf "$3"
    /bin/mv "$viejo" "$3"
    echo "No se pudo copiar la versión nueva: se deja la anterior."
  fi
else
  echo "No se pudo apartar la versión instalada: se deja como estaba."
fi
/usr/bin/open "$3"
"""


def lanzar_macos(nueva: Path, app: Path, trabajo: Path, pid: int, version: str) -> Path:
    """Deja lanzado el script que pone la `PyLore.app` nueva, ya descomprimida en `nueva`, en lugar de
    `app` en cuanto el proceso `pid` se cierre. Devuelve la ruta del script."""
    if not se_puede_escribir(app.parent):
        raise ErrorActualizacion(N_("No se puede escribir en la carpeta del programa: descarga la versión nueva desde su página."))
    script = trabajo / "install.sh"
    script.write_text(SCRIPT_MACOS, encoding="utf-8")
    (trabajo / PENDIENTE).unlink(missing_ok=True)  # si algo falla, no se reintenta en cada arranque
    subprocess.Popen(["/bin/sh", str(script), str(pid), str(nueva), str(app), str(trabajo / "install.log")],  # noqa: S603
                     start_new_session=True, env=entorno_limpio(), close_fds=True, cwd="/",
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log.info("Actualización a %s: script lanzado (%s).", version, script)
    return script


def aplicar_pendiente(tipo: str, carpeta: Path, pid: int | None = None) -> bool:
    """Instala la actualización pendiente (si es más nueva que esta versión): deja lanzado lo que
    abrirá la versión nueva en cuanto este proceso se cierre. True si quien llama debe cerrar PyLore."""
    pendiente = leer_pendiente(carpeta)
    if pendiente is None or not es_mas_nueva(pendiente["version"], __version__):
        return False
    pid = pid or os.getpid()
    nueva = pendiente["preparada"]
    if tipo in ("windows", "macos") and nueva is None:  # descarga de una versión anterior: se prepara ahora
        nueva = preparar_instalacion(tipo, pendiente["archivo"], carpeta)
    if tipo == "windows":
        lanzar_windows(nueva, system.carpeta_app(), carpeta, pid, pendiente["version"])
    elif tipo == "windows-instalado":
        lanzar_instalador(pendiente["archivo"], system.carpeta_app(), carpeta, pid, pendiente["version"])
    elif tipo == "macos" and app_macos() is not None:
        lanzar_macos(nueva, app_macos(), carpeta, pid, pendiente["version"])
    elif tipo == "appimage" and os.environ.get("APPIMAGE"):
        lanzar_appimage(pendiente["archivo"], Path(os.environ["APPIMAGE"]), pid)
        (carpeta / PENDIENTE).unlink(missing_ok=True)
    else:
        return False
    return True


def instalar_al_arrancar(carpeta: Path | None = None, tipo: str | None = None) -> bool:
    """Al abrir PyLore: si quedó una actualización descargada («Más tarde»), se instala antes de abrir
    la ventana. True si PyLore debe cerrarse ya (la versión nueva se abrirá sola)."""
    tipo = tipo or tipo_instalacion()
    carpeta = carpeta or (system.carpeta_datos() / "update")
    if tipo == "fuente" or not (carpeta / PENDIENTE).is_file():
        return False
    try:
        return aplicar_pendiente(tipo, carpeta)
    except Exception:  # noqa: BLE001 - una actualización rota no debe impedir abrir PyLore
        log.exception("No se pudo instalar la actualización pendiente; se abre la versión actual.")
        (carpeta / PENDIENTE).unlink(missing_ok=True)
        return False


# ─── Estado para la interfaz ──────────────────────────────────────────────────────────────────
@dataclass
class EstadoActualizacion:
    """Lo que ve la interfaz. `fase`: «nada», «comprobando», «disponible», «descargando», «descargada»
    (lista para instalar: se pregunta «¿Deseas actualizar ahora?») o «error»."""

    fase: str = "nada"
    novedad: dict | None = None
    progreso: float = 0.0
    mensaje: str = ""
    comprobado: float = 0.0
    tipo: str = field(default_factory=tipo_instalacion)


class Actualizador:
    """Comprobación y descarga en segundo plano (una cosa a la vez) e instalación al pedirlo."""

    def __init__(self, tipo: str | None = None, carpeta_trabajo: Path | None = None) -> None:
        self.estado = EstadoActualizacion(tipo=tipo or tipo_instalacion())
        self._lock = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._novedad: Novedad | None = None
        self._carpeta = carpeta_trabajo
        pendiente = leer_pendiente(self.carpeta()) if self.estado.tipo != "fuente" else None
        if pendiente and es_mas_nueva(pendiente["version"], __version__):
            v = pendiente["version"]
            self.estado.fase, self.estado.progreso = "descargada", 1.0
            self.estado.novedad = Novedad(version=v, pagina=f"{PAGINA_VERSIONES}tag/v{v}", beta=es_beta(v),
                                          archivo=pendiente["archivo"].name).publico()

    def carpeta(self) -> Path:
        return self._carpeta or (system.carpeta_datos() / "update")

    def limpiar_restos(self) -> None:
        """Al arrancar: borra lo que quedó de una actualización anterior (salvo una descarga pendiente
        de una versión más nueva) y apunta en el registro si la última instalación falló."""
        with self._lock:
            if self.estado.fase in ("descargando", "descargada"):
                return
        registro = self.carpeta() / "install.log"
        if registro.is_file():
            texto = registro.read_text(encoding="utf-8", errors="replace")
            if "No se pudo" in texto or "no se cerró" in texto:
                log.warning("La última actualización falló; registro de la instalación:\n%s", texto[-4000:])
        shutil.rmtree(self.carpeta(), ignore_errors=True)

    def publico(self) -> dict:
        with self._lock:
            return self.publico_sin_lock()

    def _ocupado(self) -> bool:
        return self._hilo is not None and self._hilo.is_alive()

    def comprobar(self, forzar: bool = False, esperar: bool = False) -> dict:
        with self._lock:
            reciente = time.time() - self.estado.comprobado < CADA_CUANTO
            if self._ocupado() or self.estado.fase in ("descargando", "descargada") or (reciente and not forzar):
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

    def descargar(self) -> dict:
        """Empieza a descargar la versión nueva (en segundo plano; el progreso va en `publico()`)."""
        with self._lock:
            if self._ocupado():
                return self.publico_sin_lock()
            if self._novedad is None or self.estado.fase not in ("disponible", "error"):
                raise ErrorActualizacion(N_("No hay ninguna versión nueva que instalar."))
            if self.estado.tipo == "fuente":
                raise ErrorActualizacion(N_("Desde el código fuente, actualiza con git o descarga la versión nueva desde su página."))
            self.estado.fase, self.estado.progreso, self.estado.mensaje = "descargando", 0.0, ""
            self._hilo = threading.Thread(target=self._descargar, name="descargar-actualizacion", daemon=True)
            self._hilo.start()
        return self.publico()

    def _avance(self, hecho: int, total: int) -> None:
        with self._lock:
            self.estado.progreso = hecho / total if total else 0.0

    def _descargar(self) -> None:
        try:
            trabajo = self.carpeta()
            shutil.rmtree(trabajo, ignore_errors=True)
            # Descargar es el 90 % de la barra y descomprimir (Windows y macOS) el 10 % final.
            descargado = descargar(self._novedad, trabajo, lambda h, t: self._avance(h * 0.9, t))
            preparada = preparar_instalacion(self.estado.tipo, descargado, trabajo,
                                             lambda h, t: self._avance(0.9 * t + 0.1 * h, t))
            guardar_pendiente(trabajo, self._novedad.version, descargado, preparada)
            with self._lock:
                self.estado.fase, self.estado.progreso = "descargada", 1.0
            log.info("Actualización %s descargada y comprobada.", self._novedad.version)
        except ErrorActualizacion as exc:
            with self._lock:
                self.estado.fase, self.estado.mensaje = "error", str(exc)
        except Exception:  # noqa: BLE001
            log.exception("Error descargando la actualización")
            with self._lock:
                self.estado.fase, self.estado.mensaje = "error", N_("No se pudo descargar la actualización. Los detalles están en el registro.")

    def aplicar(self) -> None:
        """«Sí, actualizar ahora»: deja lanzado el instalador; quien llama cierra PyLore a continuación."""
        with self._lock:
            if self.estado.fase != "descargada":
                raise ErrorActualizacion(N_("No hay ninguna actualización lista para instalar."))
        try:
            lanzado = aplicar_pendiente(self.estado.tipo, self.carpeta())
        except ErrorActualizacion:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("No se pudo lanzar la actualización")
            raise ErrorActualizacion(N_("No se pudo instalar la actualización. Los detalles están en el registro.")) from exc
        if not lanzado:
            raise ErrorActualizacion(N_("No hay ninguna actualización lista para instalar."))
