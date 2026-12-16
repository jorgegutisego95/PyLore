"""Registro técnico con ocultación de claves de API, y paquete de diagnóstico para pedir ayuda.

El detalle del registro depende de la versión: en las beta («0.3.0-beta.3», «1.0.0rc1»…) se guarda todo
(DEBUG, también lo de BabelDOC); en las versiones estables, lo necesario para entender un fallo (INFO).
No hay ninguna variable que activar: se lee del número de versión."""

from __future__ import annotations

import faulthandler
import json
import logging
import os
import platform
import re
import sys
import zipfile
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

_PATRONES_SECRETOS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),  # claves de Google
    re.compile(r"sk-(?:ant-)?[0-9A-Za-z_\-]{20,}"),  # claves de OpenAI / Anthropic
    re.compile(r"(?i)(key=)[^&\s\"']+"),
]
_secretos_exactos: set[str] = set()


def registrar_secreto(valor: str | None) -> None:
    """Añade un valor concreto (p. ej. la API key cargada) a la lista de ocultación."""
    if valor and len(valor) >= 8:
        _secretos_exactos.add(valor)


def ocultar_secretos(texto: str) -> str:
    for secreto in _secretos_exactos:
        texto = texto.replace(secreto, "«clave oculta»")
    for patron in _PATRONES_SECRETOS:
        texto = patron.sub(lambda m: (m.group(1) if m.groups() else "") + "«clave oculta»", texto)
    return texto


class FiltroSecretos(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            mensaje = record.getMessage()
        except Exception:  # noqa: BLE001 - nunca romper el registro
            return True
        limpio = ocultar_secretos(mensaje)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = ocultar_secretos(record.exc_text)
        if limpio != mensaje or record.args:
            record.msg, record.args = limpio, None
        return True


_RE_PREVIA = re.compile(r"(?i)(alpha|beta|rc|dev|pre|\d(a|b)\d)")


def es_beta(version: str) -> bool:
    """¿Es una versión de pruebas? «0.3.0-beta.3», «1.0.0b2», «1.0.0rc1» sí; «1.0.0» no."""
    return bool(_RE_PREVIA.search(version or ""))


def configurar_registro(ruta_log: Path, consola: bool = False, detallado: bool = False, version: str | None = None) -> None:
    """Configura el registro raíz. Al fichero: todo (DEBUG) en las beta, INFO en las estables."""
    if version is None:
        from . import __version__ as version
    exhaustivo = es_beta(version)
    raiz = logging.getLogger()
    raiz.setLevel(logging.DEBUG)
    for h in list(raiz.handlers):
        raiz.removeHandler(h)

    filtro = FiltroSecretos()
    fichero = RotatingFileHandler(ruta_log, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fichero.setLevel(logging.DEBUG if exhaustivo else logging.INFO)
    fichero.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    fichero.addFilter(filtro)
    raiz.addHandler(fichero)

    if consola:
        salida = logging.StreamHandler(sys.stdout)
        salida.setLevel(logging.DEBUG if detallado else logging.INFO)
        salida.setFormatter(logging.Formatter("%(message)s"))
        salida.addFilter(filtro)
        # Solo mensajes propios en consola; el detalle de librerías va al .log.
        salida.addFilter(lambda r: r.name.startswith("pylore") or r.levelno >= logging.ERROR)
        raiz.addHandler(salida)

    # Librerías muy habladoras: al log solo a partir de INFO/WARNING.
    for nombre in ("httpx", "httpx2", "httpcore", "httpcore2", "hpack", "asyncio", "google_genai", "urllib3", "peewee", "uvicorn.access"):
        logging.getLogger(nombre).setLevel(logging.WARNING)
    logging.getLogger("babeldoc").setLevel(logging.INFO if exhaustivo else logging.WARNING)
    logging.getLogger("pylore").info(
        "PyLore %s en %s (Python %s). Registro %s.", version, platform.platform(terse=True), platform.python_version(),
        "exhaustivo (versión beta)" if exhaustivo else "normal")


_VOLCADO = None  # archivo abierto mientras dure el programa: faulthandler escribe en él al caerse


def activar_volcado_fallos(ruta_log: Path) -> Path:
    """Si PyLore se cierra de golpe (un fallo dentro de MuPDF o de la ventana, que Python no puede
    capturar), deja en `crash.log`, junto al registro, en qué estaba cada hilo. Sin esto, el registro
    se corta sin ninguna pista. Devuelve la ruta del archivo."""
    global _VOLCADO
    ruta = ruta_log.with_name("crash.log")
    if _VOLCADO is not None:
        _VOLCADO.close()
    _VOLCADO = open(ruta, "a", encoding="utf-8")  # noqa: SIM115 - abierto hasta que se cierre el programa
    _VOLCADO.write(f"--- {datetime.now().isoformat(timespec='seconds')}: PyLore iniciado ---\n")
    _VOLCADO.flush()
    faulthandler.enable(file=_VOLCADO, all_threads=True)
    return ruta


# ─── Paquete de diagnóstico ─────────────────────────────────────────────────────────────────────
_RE_CORREO = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CAMPOS_SECRETOS = re.compile(r"(?i)(clave|key|token|secret|password|contrase)")


def anonimizar(texto: str) -> str:
    """Quita claves, correos y el nombre de usuario de las rutas («/home/ana/…» → «~/…»)."""
    texto = ocultar_secretos(texto)
    texto = _RE_CORREO.sub("«correo oculto»", texto)
    casa = str(Path.home())
    if len(casa) > 3:
        texto = texto.replace(casa, "~").replace(casa.replace("\\", "/"), "~")
    usuario = os.environ.get("USERNAME") or os.environ.get("USER") or Path.home().name
    if usuario and len(usuario) >= 3:
        texto = re.sub(rf"(?<![\w]){re.escape(usuario)}(?![\w])", "«usuario»", texto)
    return texto


def _sin_secretos(datos):
    if isinstance(datos, dict):
        return {k: ("«oculto»" if _CAMPOS_SECRETOS.search(str(k)) and v else _sin_secretos(v)) for k, v in datos.items()}
    if isinstance(datos, list):
        return [_sin_secretos(v) for v in datos]
    return datos


def crear_diagnostico(destino: Path, ruta_log: Path, ajustes: dict, uso: dict, trabajos: list[dict], version: str) -> Path:
    """ZIP para pedir ayuda: registros, ajustes sin claves, versión, plataforma, resumen de uso y estado
    de los trabajos. Nada de claves ni datos personales: todo pasa por `anonimizar` y los trabajos se
    resumen sin nombres de archivo."""
    info = {
        "pylore": version, "beta": es_beta(version), "fecha": datetime.now().isoformat(timespec="seconds"),
        "sistema": platform.platform(terse=True), "python": platform.python_version(), "arquitectura": platform.machine(),
    }
    for paquete in ("babeldoc", "pymupdf", "google-genai", "openai", "anthropic", "fastapi"):
        try:
            from importlib.metadata import version as version_de

            info[paquete] = version_de(paquete)
        except Exception:  # noqa: BLE001 - paquete opcional
            pass
    resumen = [{"estado": t.get("estado"), "paginas": t.get("paginas_total") or t.get("paginas"),
                "modelo": t.get("modelo") or (t.get("metricas") or {}).get("modelo_final"),
                "metricas": t.get("metricas") or {}, "mensaje": t.get("mensaje") or ""} for t in trabajos]
    destino.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("version.json", json.dumps(info, ensure_ascii=False, indent=1))
        z.writestr("ajustes.json", anonimizar(json.dumps(_sin_secretos(ajustes), ensure_ascii=False, indent=1)))
        z.writestr("uso.json", anonimizar(json.dumps(uso, ensure_ascii=False, indent=1)))
        z.writestr("trabajos.json", anonimizar(json.dumps(resumen, ensure_ascii=False, indent=1)))
        for i in range(4):
            ruta = ruta_log if i == 0 else ruta_log.with_name(f"{ruta_log.name}.{i}")
            if ruta.is_file():
                z.writestr(ruta.name, anonimizar(ruta.read_text(encoding="utf-8", errors="replace")))
        volcado = ruta_log.with_name("crash.log")
        if volcado.is_file():
            z.writestr(volcado.name, anonimizar(volcado.read_text(encoding="utf-8", errors="replace")[-200_000:]))
    return destino
