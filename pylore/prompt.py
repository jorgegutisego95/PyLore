"""Instrucciones de traducción (prompt de sistema).

BabelDOC construye el resto del prompt (formato de lote, marcadores de estilo y fórmulas,
términos del glosario que aparecen en cada fragmento). Aquí van las reglas de dominio.

Van en inglés aunque la interfaz esté en español: los modelos las siguen igual de bien para
cualquier idioma de destino y ocupan menos tokens (se envían en cada petición).
"""

from __future__ import annotations

from . import idiomas
from .glosario import EntradaGlosario


def construir_prompt_sistema(
    lang_in: str = "auto", lang_out: str = idiomas.DESTINO_POR_DEFECTO, glosario: list[EntradaGlosario] | None = None
) -> str:
    """Reglas de traducción fiel y completa para manuales de rol.

    El glosario se pasa a BabelDOC como objeto y solo se envían los términos presentes en
    cada lote; si se incluye aquí (`glosario`), se añade completo (útil para la CLI de pruebas).
    """
    destino = idiomas.destino(lang_out)
    origen = idiomas.nombre_origen_en(lang_in)
    origen_txt = "detect it automatically" if lang_in == "auto" else origen
    reglas = [
        "You are a professional translator of tabletop role-playing game (RPG) manuals.",
        f"Translate into {destino.nombre_en} FAITHFULLY, LITERALLY AND COMPLETELY. Source language: {origen_txt}.",
        "RULES:",
        "1. Translate every sentence in full. NEVER summarize, shorten, omit, simplify, adapt or «improve» the content.",
        "2. Output only the translation in the requested format: no introductions, notes or comments.",
        "3. Keep EXACTLY every marker, tag and placeholder ({v1}, <style id='1'>…</style>, <b1>…</b1>): "
        "do not translate, drop, duplicate or reorder them.",
        "4. Do NOT translate: proper names of characters, places, ships or organizations; dice notation "
        "(1d20, 2d6+3, d100); game stat abbreviations (STR, DEX, HP, AC, DC, XP, HD…); numbers. "
        "Do translate the ordinary words around them.",
        "5. Italics, bold text, tables, headings and footnotes must be translated too.",
    ]
    if destino.nota:
        reglas.append(f"6. {destino.nota}")
    if glosario:
        reglas.append("MANDATORY GLOSSARY (always use these equivalents):")
        reglas.extend(f"- {e.original} → {e.traduccion}" for e in glosario)
    return "\n".join(reglas)


def prompt_parrafo(lang_out: str, texto: str) -> str:
    """Petición de un párrafo suelto (ruta de reserva de BabelDOC)."""
    destino = idiomas.destino(lang_out)
    return (
        f"Translate the following text into {destino.nombre_en}. Output ONLY the translation, keeping markers "
        f"such as {{v1}} or <style id='1'>…</style> exactly as they are.\n\n{texto}"
    )
