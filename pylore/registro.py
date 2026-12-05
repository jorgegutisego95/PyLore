"""Registro detallado en `traductor_rol.log`, con ocultación de claves de API."""

from __future__ import annotations

import logging
import re
import sys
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


def configurar_registro(ruta_log: Path, consola: bool = False, detallado: bool = False) -> None:
    """Configura el registro raíz: todo (DEBUG) al fichero; a consola solo si se pide."""
    raiz = logging.getLogger()
    raiz.setLevel(logging.DEBUG)
    for h in list(raiz.handlers):
        raiz.removeHandler(h)

    filtro = FiltroSecretos()
    fichero = RotatingFileHandler(ruta_log, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fichero.setLevel(logging.DEBUG)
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
    logging.getLogger("babeldoc").setLevel(logging.INFO)
