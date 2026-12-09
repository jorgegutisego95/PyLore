"""Catálogo de idiomas: destino elegible por el usuario y origen detectado automáticamente.

Los códigos de destino son los que entiende BabelDOC para elegir la tipografía de salida
(`zh-CN`/`zh-TW`/`ja`/`ko-KR` activan las fuentes CJK; el resto usa Noto Sans, que cubre
alfabetos latino, griego y cirílico). Los idiomas de escritura de derecha a izquierda
(árabe, hebreo…) no están porque BabelDOC no los maqueta bien.

Idioma de la interfaz (español u inglés).

El texto original está en español y sirve de clave; `resources/i18n/en.json` tiene la traducción al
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
from dataclasses import dataclass
from functools import lru_cache

from . import system

log = logging.getLogger(__name__)


# ─── idiomas ───────────────────────────────────────────────────────────────────────────────────

DESTINO_POR_DEFECTO = "es"


@dataclass(frozen=True)
class Idioma:
    codigo: str  # código que se pasa a BabelDOC y se usa en el nombre del archivo
    nombre: str  # nombre en la interfaz (en español)
    nombre_en: str  # nombre para el modelo (los prompts van en inglés: menos tokens y más universales)
    nota: str = ""  # matiz regional para el modelo
    cjk: bool = False  # escritura sin espacios: el texto traducido ocupa muchos menos caracteres

    @property
    def base(self) -> str:
        return base(self.codigo)


DESTINOS: tuple[Idioma, ...] = (
    Idioma("es", "Español (España)", "Spanish from Spain (es-ES)",
           "Use peninsular vocabulary and «vosotros» for the second person plural."),
    Idioma("es-419", "Español (Latinoamérica)", "Latin American Spanish (es-419)",
           "Use neutral Latin American vocabulary and «ustedes» for the second person plural."),
    Idioma("en", "Inglés", "English"),
    Idioma("fr", "Francés", "French"),
    Idioma("de", "Alemán", "German"),
    Idioma("it", "Italiano", "Italian"),
    Idioma("pt-PT", "Portugués (Portugal)", "European Portuguese (pt-PT)"),
    Idioma("pt-BR", "Portugués (Brasil)", "Brazilian Portuguese (pt-BR)"),
    Idioma("ca", "Catalán", "Catalan"),
    Idioma("gl", "Gallego", "Galician"),
    Idioma("eu", "Euskera", "Basque"),
    Idioma("nl", "Neerlandés", "Dutch"),
    Idioma("pl", "Polaco", "Polish"),
    Idioma("ru", "Ruso", "Russian"),
    Idioma("uk", "Ucraniano", "Ukrainian"),
    Idioma("ja", "Japonés", "Japanese", cjk=True),
    Idioma("zh-CN", "Chino simplificado", "Simplified Chinese", cjk=True),
    Idioma("zh-TW", "Chino tradicional", "Traditional Chinese (Taiwan)", cjk=True),
    Idioma("ko-KR", "Coreano", "Korean", cjk=True),
)
_POR_CODIGO = {i.codigo.lower(): i for i in DESTINOS}

# Nombres de idiomas de origen (detectados o elegidos) para la interfaz y el prompt.
ORIGENES: dict[str, tuple[str, str]] = {
    "en": ("inglés", "English"), "es": ("español", "Spanish"), "fr": ("francés", "French"),
    "de": ("alemán", "German"), "it": ("italiano", "Italian"), "pt": ("portugués", "Portuguese"),
    "ca": ("catalán", "Catalan"), "nl": ("neerlandés", "Dutch"), "pl": ("polaco", "Polish"),
    "ru": ("ruso", "Russian"), "uk": ("ucraniano", "Ukrainian"), "ja": ("japonés", "Japanese"),
    "zh": ("chino", "Chinese"), "ko": ("coreano", "Korean"), "el": ("griego", "Greek"),
}


def base(codigo: str) -> str:
    """'pt-BR' → 'pt'; 'zh_cn' → 'zh'."""
    return codigo.replace("_", "-").split("-")[0].lower()


def destino(codigo: str | None) -> Idioma:
    """Idioma de destino por código (sin distinguir mayúsculas). ValueError si no está en el catálogo."""
    i = _POR_CODIGO.get((codigo or DESTINO_POR_DEFECTO).replace("_", "-").lower())
    if i is None:
        raise ValueError(f"Idioma de destino no admitido: {codigo}")
    return i


def nombre_origen_en(codigo: str) -> str:
    if codigo == "auto":
        return "auto-detect"
    return ORIGENES.get(base(codigo), ("", codigo))[1]


def mismo_idioma(origen: str, destino_: str) -> bool:
    return base(origen) == base(destino_)


def sufijo_archivo(codigo: str) -> str:
    """Sufijo de los PDF generados: «-es», «-pt-br», «-zh-cn»…"""
    return "-" + codigo.lower()


def catalogo_idiomas() -> list[dict]:
    """Para la interfaz web."""
    return [{"codigo": i.codigo, "nombre": i.nombre} for i in DESTINOS]



# ─── textos ────────────────────────────────────────────────────────────────────────────────────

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
    ruta = system.recurso("resources", "i18n", f"{idioma}.json")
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
    estados): la interfaz los traduce al pintarlos y `packaging/i18n_tool.py` los encuentra.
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
