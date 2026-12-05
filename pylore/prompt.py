"""Instrucciones de traducción del proyecto (prompt de sistema).

BabelDOC construye el resto del prompt (formato de lote, marcadores de estilo y fórmulas,
términos del glosario que aparecen en cada fragmento). Aquí van las reglas de dominio.
"""

from __future__ import annotations

from .glosario import EntradaGlosario

NOMBRES_IDIOMA = {
    "auto": "detección automática",
    "en": "inglés",
    "fr": "francés",
    "de": "alemán",
    "it": "italiano",
    "pt": "portugués",
    "ja": "japonés",
    "zh": "chino",
    "ko": "coreano",
    "ru": "ruso",
    "pl": "polaco",
    "nl": "neerlandés",
    "ca": "catalán",
}


def construir_prompt_sistema(lang_in: str = "auto", glosario: list[EntradaGlosario] | None = None) -> str:
    """Reglas de traducción fiel y completa para manuales de rol, en castellano de España.

    El glosario se pasa a BabelDOC como objeto y solo se envían los términos presentes en
    cada lote; si se incluye aquí (`glosario`), se añade completo (útil para la CLI de pruebas).
    """
    origen = NOMBRES_IDIOMA.get(lang_in, lang_in)
    reglas = [
        "Eres un traductor profesional especializado en manuales de juegos de rol.",
        "Traduce al castellano de España (es-ES) de forma FIEL, LITERAL Y COMPLETA.",
        "",
        "REGLAS ESTRICTAS:",
        "1. Traduce cada frase íntegra. NUNCA resumas, acortes, omitas, simplifiques, adaptes ni «mejores» el contenido.",
        "2. Devuelve únicamente la traducción en el formato pedido, sin introducciones, notas ni comentarios.",
        "3. Usa un castellano de España natural y preciso, propio de manuales de rol "
        "(«vosotros» para la segunda persona del plural, léxico peninsular).",
        "4. Conserva EXACTAMENTE todos los marcadores, etiquetas y placeholders (por ejemplo {v1}, "
        "<style id='1'>…</style>, <b1>…</b1>): no los traduzcas, elimines, dupliques ni reordenes su contenido.",
        "5. NO traduzcas: nombres propios de personajes, lugares, naves u organizaciones; notación de dados "
        "(1d20, 2d6+3, d100, 3d6×10); siglas y abreviaturas de atributos o estadísticas de juego "
        "(STR, DEX, CON, INT, WIS, CHA, HP, AC, DC, XP, Init, Atk, HD, MV, Act, SV, Fort, Ref, Will, AL…); "
        "ni valores numéricos. Sí traduce las palabras normales que los rodean.",
        "6. El texto en cursiva, negrita, tablas, encabezados y notas al pie también se traduce completo.",
        f"7. Idioma de origen: {origen}. Idioma de destino: castellano de España.",
    ]
    if glosario:
        reglas.append("")
        reglas.append("GLOSARIO OBLIGATORIO (usa siempre estas equivalencias):")
        reglas.extend(f"- {e.original} → {e.traduccion}" for e in glosario)
    return "\n".join(reglas)
