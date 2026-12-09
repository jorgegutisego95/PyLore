"""Utilidades de PDF: rangos de páginas, validación y detección del idioma de origen."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pymupdf

from .textos import tr

# Palabras muy frecuentes por idioma (para detectar el idioma de origen y texto sin traducir).
PALABRAS_FRECUENTES: dict[str, frozenset[str]] = {
    "en": frozenset(
        "the and of to is are with you your that this for from on or be it they their there will can "
        "if when which have has into at by an as was not its but all any each them were would".split()
    ),
    "fr": frozenset("le la les des et est une un du que qui dans pour sur avec vous nous pas sont ce aux ou".split()),
    "de": frozenset("der die das und ist nicht mit sich auf für den dem ein eine zu von sie es auch wird".split()),
    "it": frozenset("il lo la gli le di che è e un una per con non sono nel della del alla questo si".split()),
    "pt": frozenset("o os as de que e do da em um uma para com não se na no por mais dos das você".split()),
    "es": frozenset("el la los las de que y en un una para con no se por del al lo como más su sus es".split()),
}
_RE_PALABRA = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)


def palabras(texto: str) -> list[str]:
    return [p.lower() for p in _RE_PALABRA.findall(texto)]


def proporciones_idioma(texto: str) -> dict[str, float]:
    ps = palabras(texto)
    if not ps:
        return {}
    cuenta = Counter(ps)
    total = len(ps)
    return {idioma: sum(cuenta[w] for w in vocab) / total for idioma, vocab in PALABRAS_FRECUENTES.items()}


# Escrituras que delatan el idioma por sí solas (rangos Unicode).
_ESCRITURAS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ja", re.compile(r"[\u3040-\u30ff]")),  # hiragana/katakana (antes que el chino: el japonés también usa kanji)
    ("ko", re.compile(r"[\uac00-\ud7af]")),  # hangul
    ("zh", re.compile(r"[\u4e00-\u9fff]")),  # ideogramas CJK
    ("uk", re.compile(r"[іїєґІЇЄҐ]")),  # letras exclusivas del ucraniano
    ("ru", re.compile(r"[\u0400-\u04ff]")),  # cirílico
    ("el", re.compile(r"[\u0370-\u03ff]")),  # griego
)


def _por_escritura(texto: str) -> str | None:
    letras = sum(c.isalpha() for c in texto)
    if not letras:
        return None
    for idioma, patron in _ESCRITURAS:
        n = len(patron.findall(texto))
        # El ucraniano se distingue del ruso por unas pocas letras exclusivas.
        if (idioma == "uk" and n >= 3) or n / letras >= 0.2:
            return idioma
    return None


def detectar_idioma(texto: str, por_defecto: str = "en") -> str:
    """Idioma de origen: primero por escritura (CJK, cirílico, griego) y luego por palabras frecuentes."""
    por_escritura = _por_escritura(texto)
    if por_escritura:
        return por_escritura
    props = proporciones_idioma(texto)
    if not props:
        return por_defecto
    idioma, valor = max(props.items(), key=lambda kv: kv[1])
    return idioma if valor >= 0.08 else por_defecto


def numero_paginas(pdf: Path) -> int:
    with pymupdf.open(pdf) as doc:
        return doc.page_count


def es_pdf_valido(pdf: Path) -> bool:
    if not pdf.is_file() or pdf.stat().st_size == 0:
        return False
    try:
        with pymupdf.open(pdf) as doc:
            return doc.page_count > 0 and not doc.needs_pass
    except Exception:  # noqa: BLE001
        return False


def analizar_paginas(especificacion: str | None, total: int) -> list[int]:
    """'1-3,5,8-' → [1,2,3,5,8,…,total] (base 1). Vacío = todas. Lanza ValueError si no es válida."""
    if not especificacion or not especificacion.strip():
        return list(range(1, total + 1))
    elegidas: set[int] = set()
    for trozo in especificacion.replace(" ", "").split(","):
        if not trozo:
            continue
        if not re.fullmatch(r"\d*-?\d*", trozo) or trozo == "-":
            raise ValueError(tr("Rango de páginas no válido: «{rango}». Usa algo como 1-3,5,8-10.", rango=trozo))
        if "-" in trozo:
            ini_s, fin_s = trozo.split("-", 1)
            ini = int(ini_s) if ini_s else 1
            fin = int(fin_s) if fin_s else total
            if ini < 1 or fin < ini:
                raise ValueError(tr("Rango de páginas no válido: «{rango}».", rango=trozo))
            elegidas.update(range(ini, min(fin, total) + 1))
        else:
            n = int(trozo)
            if n < 1:
                raise ValueError(tr("Número de página no válido: «{n}».", n=trozo))
            if n <= total:
                elegidas.add(n)
    if not elegidas:
        raise ValueError(tr("El rango «{rango}» no coincide con ninguna página (el PDF tiene {total}).", rango=especificacion, total=total))
    return sorted(elegidas)


def compactar_paginas(paginas: list[int]) -> str:
    """[1,2,3,5] → '1-3,5' (formato que entiende BabelDOC)."""
    if not paginas:
        return ""
    trozos: list[str] = []
    ini = prev = paginas[0]
    for p in paginas[1:] + [None]:  # type: ignore[list-item]
        if p is not None and p == prev + 1:
            prev = p
            continue
        trozos.append(str(ini) if ini == prev else f"{ini}-{prev}")
        if p is not None:
            ini = prev = p
    return ",".join(trozos)


def texto_muestra(pdf: Path, paginas: list[int], max_chars: int = 6000) -> str:
    trozos: list[str] = []
    with pymupdf.open(pdf) as doc:
        for n in paginas:
            trozos.append(doc[n - 1].get_text("text"))
            if sum(map(len, trozos)) >= max_chars:
                break
    return "\n".join(trozos)[:max_chars]


def familia_tipografica(pdf: Path, paginas: list[int], muestra: int = 8) -> str:
    """'serif' o 'sans-serif' según la letra dominante del texto original (PyMuPDF marca cada
    fragmento con remates en el bit 4 de `flags`). BabelDOC no puede reutilizar las fuentes del PDF
    (suelen venir recortadas, sin ñ ni tildes), pero sí elegir una familia parecida."""
    con = sin = 0
    with pymupdf.open(pdf) as doc:
        for n in paginas[:muestra]:
            for bloque in doc[n - 1].get_text("dict")["blocks"]:
                for linea in bloque.get("lines", []):
                    for s in linea["spans"]:
                        k = len(s["text"].strip())
                        if s["flags"] & 4:
                            con += k
                        else:
                            sin += k
    return "serif" if con >= sin else "sans-serif"


def estimar_peticiones(pdf: Path, paginas: list[int], lotes_por_peticion: int = 1) -> dict[str, int]:
    """Estimación orientativa del coste antes de traducir.

    Calibrado con mediciones reales: ~2,5 bloques de texto de PyMuPDF por lote de BabelDOC (las
    celdas de tabla cuentan como bloques sueltos). Con el agrupador, cada petición junta de media la
    mitad de `lotes_por_peticion` (los lotes llegan escalonados) más un par de reintentos sueltos:
    10 páginas → 69 lotes → 19 peticiones medidas (estimación: 20).
    """
    bloques = caracteres = 0
    with pymupdf.open(pdf) as doc:
        for n in paginas:
            for b in doc[n - 1].get_text("blocks"):
                texto = b[4].strip()
                if len(texto) >= 2:
                    bloques += 1
                    caracteres += len(texto)
    lotes = max(1, round(bloques / 2.5 + 0.49)) if bloques else 0
    if lotes and lotes_por_peticion > 1:
        peticiones = min(lotes, -(-lotes * 2 // lotes_por_peticion) + 2)
    else:
        peticiones = lotes
    return {"peticiones": peticiones, "caracteres": caracteres, "paginas": len(paginas)}
