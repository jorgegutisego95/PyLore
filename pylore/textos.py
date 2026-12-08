"""Idioma de la interfaz (español u inglés).

El texto original está en español y sirve de clave; `recursos/i18n/en.json` tiene la traducción al
inglés. Ese mismo catálogo lo usa la interfaz web (ver `/api/i18n.js`), así cada texto se traduce
una sola vez.

    tr("Traducción cancelada.")                          → "Translation cancelled."
    tr("Quedan {n} páginas.", n=3)                       → "{n} pages left." con n=3

Si falta una traducción se muestra el texto en español (nunca un hueco). La prueba
`tests/test_textos.py` comprueba que no falte ninguna.
"""

from __future__ import annotations

import json
import locale
import logging
import os
import re
import sys
import threading
from functools import lru_cache

from . import rutas

log = logging.getLogger("pylore.textos")

IDIOMAS_INTERFAZ = ("es", "en")
OPCIONES_IDIOMA = ("auto", *IDIOMAS_INTERFAZ)

_idioma = "es"
_lock = threading.Lock()


def clave(texto: str) -> str:
    """Normaliza espacios (igual que la interfaz) para que los saltos de línea no cambien la clave."""
    return " ".join(texto.split())


@lru_cache(maxsize=4)
def catalogo(idioma: str) -> dict[str, str]:
    if idioma == "es":
        return {}
    ruta = rutas.recurso("recursos", "i18n", f"{idioma}.json")
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("No se pudo leer el catálogo %s (%s); se usa el español.", ruta, exc)
        return {}
    return {clave(k): v for k, v in datos.items() if not k.startswith("_")}


def es_espanol(nombre: str) -> bool:
    """«es_ES.UTF-8», «es-419», «Spanish_Spain» (nombre de Windows) o «Español» → True."""
    n = nombre.strip().lower()
    return bool(re.match(r"es(?:[_\-.@]|$)", n)) or n.startswith(("spanish", "español"))


def _idioma_windows() -> str | None:
    """Idioma de la interfaz de Windows (el que eligió el usuario), p. ej. «es_ES»."""
    try:
        import ctypes

        return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except Exception:  # noqa: BLE001 - sin ctypes/windll (no es Windows) o idioma desconocido
        return None


def idioma_del_sistema() -> str:
    """'es' si el sistema está en español; si no, 'en'."""
    candidatos = [os.environ.get(v, "") for v in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE")]
    if sys.platform.startswith("win"):
        candidatos.append(_idioma_windows() or "")
    try:
        candidatos.append(locale.getlocale()[0] or "")
    except ValueError:
        pass
    for c in candidatos:
        if c and c not in ("C", "POSIX") and not c.startswith(("C.", "POSIX.")):
            return "es" if es_espanol(c) else "en"
    return "es"


def resolver(preferencia: str | None) -> str:
    """'auto' → idioma del sistema; un valor desconocido → español."""
    if preferencia == "auto" or not preferencia:
        return idioma_del_sistema()
    return preferencia if preferencia in IDIOMAS_INTERFAZ else "es"


def fijar_idioma(preferencia: str | None) -> str:
    global _idioma
    with _lock:
        _idioma = resolver(preferencia)
    return _idioma


def idioma_actual() -> str:
    return _idioma


def N_(texto: str) -> str:  # noqa: N802 - convención de gettext
    """Marca un texto fijo para el catálogo sin traducirlo aquí (se traduce al mostrarlo).

    Para textos que se guardan o viajan antes de mostrarse (mensajes de error de clase, etapas,
    estados): la interfaz los traduce al pintarlos y `empaquetado/extraer_textos.py` los encuentra.
    """
    return texto


def tr(texto: str, **valores) -> str:
    """Texto en el idioma de la interfaz, con `{nombre}` sustituidos por `valores`."""
    plantilla = catalogo(_idioma).get(clave(texto), texto) if _idioma != "es" else texto
    if not valores:
        return plantilla
    try:
        return plantilla.format(**valores)
    except (KeyError, IndexError, ValueError):
        return texto.format(**valores)
