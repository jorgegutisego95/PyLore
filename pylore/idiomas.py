"""Catálogo de idiomas: destino elegible por el usuario y origen detectado automáticamente.

Los códigos de destino son los que entiende BabelDOC para elegir la tipografía de salida
(`zh-CN`/`zh-TW`/`ja`/`ko-KR` activan las fuentes CJK; el resto usa Noto Sans, que cubre
alfabetos latino, griego y cirílico). Los idiomas de escritura de derecha a izquierda
(árabe, hebreo…) no están porque BabelDOC no los maqueta bien.
"""

from __future__ import annotations

from dataclasses import dataclass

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


def catalogo() -> list[dict]:
    """Para la interfaz web."""
    return [{"codigo": i.codigo, "nombre": i.nombre} for i in DESTINOS]
