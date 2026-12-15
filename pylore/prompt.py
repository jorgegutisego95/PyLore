"""Instrucciones de traducción (prompt de sistema).

BabelDOC construye el resto del prompt (formato de lote, marcadores de estilo y fórmulas,
términos del glosario que aparecen en cada fragmento). Aquí van las reglas de dominio.

Van en inglés aunque la interfaz esté en español: los modelos las siguen igual de bien para
cualquier idioma de destino y ocupan menos tokens (se envían en cada petición).
"""

from __future__ import annotations

from . import i18n
from .glossary import EntradaGlosario

# Siglas de juego y de monedas en las ediciones en español (las de las reglas d20 traducidas): el
# modelo las usaba a veces en inglés y a veces traducidas («DC» y «CD» en la misma página).
SIGLAS: dict[str, tuple[tuple[str, str], ...]] = {
    "es": (("AC", "CA"), ("DC", "CD"), ("HD", "DG"), ("hp", "pg"), ("XP", "PX"), ("Init", "Ini"), ("Atk", "Atq"),
           ("MV", "Mov"), ("SV", "TS"), ("Fort", "Fort"), ("Ref", "Ref"), ("Will", "Vol"), ("AL", "Al"),
           ("STR", "FUE"), ("DEX", "DES"), ("CON", "CON"), ("INT", "INT"), ("WIS", "SAB"), ("CHA", "CAR"),
           ("gp", "po"), ("sp", "pp"), ("cp", "pc"), ("pp", "ppt"), ("ep", "pe")),
}
EJEMPLOS = {"es": "Ini +1; Atq mordisco +3 cuerpo a cuerpo (1d6); CA 12; DG 3d8; pg 16; TS Fort +4, Vol +1"}


def construir_prompt_sistema(
    lang_in: str = "auto", lang_out: str = i18n.DESTINO_POR_DEFECTO, glosario: list[EntradaGlosario] | None = None,
    fragmento: str | None = None, indicaciones: str | None = None,
) -> str:
    """Reglas de traducción fiel y completa para manuales de rol.

    El glosario se pasa a BabelDOC como objeto y solo se envían los términos presentes en
    cada lote; si se incluye aquí (`glosario`), se añade completo (útil para la CLI de pruebas).

    `fragmento` e `indicaciones` vienen de «Retraducir lo seleccionado»: la parte de la traducción
    anterior que el usuario marcó como mal y lo que pide para arreglarla.
    """
    destino = i18n.destino(lang_out)
    origen = i18n.nombre_origen_en(lang_in)
    origen_txt = "detect it automatically" if lang_in == "auto" else origen
    abreviaturas = SIGLAS.get(destino.base)
    if abreviaturas:
        siglas = ("use the standard abbreviations of the target language's editions: "
                  + ", ".join(f"{o} → {t}" for o, t in abreviaturas) + ".")
        ejemplo = ("Example: 'Init +1; Atk bite +3 melee (1d6); AC 12; HD 3d8; hp 16; SV Fort +4, Will +1' → "
                   f"'{EJEMPLOS[destino.base]}'. ")
    else:
        siglas = ("use the standard abbreviations of the target language's RPG editions when there are "
                  "well-established ones; otherwise keep the source abbreviations.")
        ejemplo = ""
    reglas = [
        "You are a professional translator of tabletop role-playing game (RPG) manuals.",
        f"Translate into {destino.nombre_en} FAITHFULLY, LITERALLY AND COMPLETELY. Source language: {origen_txt}.",
        "RULES:",
        "1. Translate every sentence in full. NEVER summarize, shorten, omit, simplify, adapt or «improve» the content.",
        "2. Output only the translation in the requested format: no introductions, notes or comments.",
        "3. Keep EXACTLY every marker, tag and placeholder ({v1}, <style id='1'>…</style>, <b1>…</b1>): "
        "do not translate, drop, duplicate or reorder them. Words in bold or italics come wrapped in "
        "<style id='N'>…</style>: wrap their translation in the same tag, even if the word order changes.",
        "4. Do NOT translate: invented proper names of characters, places, ships or organizations (Emirikol, "
        "Lankhmar); dice notation (1d20, 2d6+3, d100); numbers.",
        f"5. Game stat and currency abbreviations (AC, DC, HD, hp, XP, Init, Atk, SV, Will, STR, gp, sp…): {siglas} "
        "Write each one the same way everywhere: in stat blocks and in running text. In stat blocks translate the "
        f"ordinary words too. {ejemplo}The creature name that opens a stat block is translated.",
        "6. Names made of ordinary words ARE translated, always the same way: places and objects like 'the Shifting "
        "Tower', epithets like 'Emirikol the Chaotic', titles like 'Captain Rhak', and the names of spells, items, "
        "monsters, areas and abilities (also in italics, lists and stat blocks). Full words such as Strength, "
        "Fortitude or Reflex are translated too. Use the established term of the target language's edition when "
        "there is one. Be consistent across the whole document.",
        "7. Translate EVERYTHING else: italics, bold, tables, footnotes, headings and titles (also in CAPITAL "
        "LETTERS, keeping the capitals) and running headers such as 'Page 12'.",
        "8. A word may be split by a hyphen between the end of one paragraph and the start of the next "
        "(e.g. 'won-' + 'derful castle'): translate that word once, where it starts, and never repeat it. Inside a "
        "text, a hyphen followed by a space that splits a word ('an- ticipating') is a line-break leftover: write the "
        "translated word whole.",
    ]
    if destino.nota:
        reglas.append(f"9. {destino.nota}")
    if fragmento or indicaciones:
        reglas.append("REVIEW REQUEST: this page was already translated and the user found problems in the result.")
        if fragmento:
            reglas.append(f"The user marked this part of the previous translation as wrong: «{fragmento}». Translate the "
                          "source text it comes from again with special care.")
        if indicaciones:
            reglas.append(f"The user's notes (follow them as long as they do not break rules 1-3): {indicaciones}")
    if glosario:
        reglas.append("MANDATORY GLOSSARY (always use these equivalents):")
        reglas.extend(f"- {e.original} → {e.traduccion}" for e in glosario)
    return "\n".join(reglas)


def prompt_parrafo(lang_out: str, texto: str) -> str:
    """Petición de un párrafo suelto (ruta de reserva de BabelDOC)."""
    destino = i18n.destino(lang_out)
    return (
        f"Translate the following text into {destino.nombre_en}. Output ONLY the translation, keeping markers "
        f"such as {{v1}} or <style id='1'>…</style> exactly as they are.\n\n{texto}"
    )
