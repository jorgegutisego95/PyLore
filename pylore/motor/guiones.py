"""Guion en las palabras que BabelDOC parte al final de línea.

Cuando la traducción no cabe ni con la letra al mínimo, la maquetación de BabelDOC (compilada, sin
opciones para esto) parte palabras por cualquier letra y sin guion: «de s / u propia», «aq / uí».
En su PDF se distingue un corte normal (la línea acaba en espacio) de uno a mitad de palabra (acaba
en letra, llega al borde del párrafo y la siguiente línea empieza por minúscula). En estos últimos, PyLore dibuja
el guion que falta justo detrás de la última letra, con la misma letra, tamaño y color.

Solo se tocan líneas compuestas por BabelDOC (fuentes Noto): el texto que se queda sin traducir
conserva la fuente original y sus líneas no llevan espacio final.
"""

from __future__ import annotations

import functools
import logging
import re
from pathlib import Path

import pymupdf

log = logging.getLogger("pylore.motor.guiones")

GUION = "-"


def _es_babeldoc(fuente: str) -> bool:
    return "Noto" in fuente


@functools.lru_cache(maxsize=16)
def _archivo_fuente(fuente: str) -> str | None:
    """Archivo de Noto (caché de BabelDOC) que corresponde al nombre de fuente del PDF."""
    familia = "Sans" if "Sans" in fuente else "Serif"
    negrita, cursiva = "Bold" in fuente, "Italic" in fuente
    estilo = ("Bold" if negrita else "") + ("Italic" if cursiva else "") or "Regular"
    try:
        from babeldoc.assets.assets import get_font_and_metadata

        return str(get_font_and_metadata(f"Noto{familia}-{estilo}.ttf")[0])
    except Exception:  # noqa: BLE001 - sin la caché se usa una letra interna de MuPDF
        return None


_PALABRA = re.compile(r"\w+")


def _lineas(pagina: pymupdf.Page) -> list[list[dict]]:
    """Líneas de cada bloque con algún carácter, conservando los espacios finales."""
    datos = pagina.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
    return [[ln for ln in b.get("lines", []) if any(s["chars"] for s in ln["spans"])] for b in datos["blocks"]]


def _texto(linea: dict) -> str:
    return "".join(c["c"] for s in linea["spans"] for c in s["chars"])


def vocabulario(paginas: list[pymupdf.Page]) -> set[str]:
    """Palabras que aparecen en mitad de alguna línea (las de los bordes pueden ser trozos)."""
    voc: set[str] = set()
    for p in paginas:
        for bloque in _lineas(p):
            for ln in bloque:
                voc.update(w.lower() for w in _PALABRA.findall(_texto(ln))[1:-1])
    return voc


def _es_corte(final: str, inicio: str, voc: set[str]) -> bool:
    """¿«final|inicio» es una palabra partida? Sí si la palabra unida existe en el documento, o si los
    trozos no existen como palabras; si ambos son palabras («estatuas|durante»), es un salto normal."""
    a, b = final.lower(), inicio.lower()
    if a + b in voc:
        return True
    return (a not in voc and b not in voc) or (len(a) <= 2 and a not in voc) or (len(b) <= 2 and b not in voc)


def cortes(pagina: pymupdf.Page, voc: set[str] | None = None) -> list[dict]:
    """Últimos caracteres de las líneas partidas a mitad de palabra (con su fuente, tamaño y color)."""
    voc = vocabulario([pagina]) if voc is None else voc
    salida = []
    lineas = _lineas(pagina)
    # Guiones ya puestos (al reanudar un trabajo el tramo vuelve a pasar por aquí): no se repiten.
    puestos = [(c["bbox"][0], c["origin"][1]) for bloque in lineas for ln in bloque for s in ln["spans"]
               for c in s["chars"] if c["c"] == GUION]
    for bloque in lineas:
        derecha = max((ln["bbox"][2] for ln in bloque), default=0)
        for actual, siguiente in zip(bloque, bloque[1:], strict=False):
            if abs(actual["dir"][1]) > 0.01 or siguiente["bbox"][1] <= actual["bbox"][1]:
                continue  # texto girado o líneas que no van una debajo de otra
            span = next(s for s in reversed(actual["spans"]) if s["chars"])
            primero = next(s for s in siguiente["spans"] if s["chars"])
            ultimo, inicial = span["chars"][-1], primero["chars"][0]
            if not (_es_babeldoc(span["font"]) and _es_babeldoc(primero["font"])):
                continue
            llena = derecha - ultimo["bbox"][2] < span["size"] * 4  # BabelDOC la cortó por falta de sitio
            if not (llena and ultimo["c"].isalpha() and inicial["c"].isalpha() and inicial["c"].islower()):
                continue
            final, inicio = _PALABRA.findall(_texto(actual))[-1], _PALABRA.findall(_texto(siguiente))[0]
            ya = any(abs(x - ultimo["bbox"][2]) < 1 and abs(y - ultimo["origin"][1]) < 1 for x, y in puestos)
            if not ya and _es_corte(final, inicio, voc):
                salida.append({"x": ultimo["bbox"][2], "y": ultimo["origin"][1], "fuente": span["font"],
                               "tamano": span["size"], "color": span["color"], "palabra": f"{final}|{inicio}"})
    return salida


def reparar(pdf: Path, indices: list[int] | None = None) -> int:
    """Añade el guion que falta en las palabras partidas. Devuelve cuántos guiones se han puesto."""
    total = 0
    with pymupdf.open(pdf) as doc:
        voc = vocabulario(list(doc))
        for i in indices if indices is not None else range(doc.page_count):
            if i >= doc.page_count:
                continue
            pagina = doc[i]
            nombres: dict[str, str] = {}
            for c in cortes(pagina, voc):
                archivo = _archivo_fuente(c["fuente"])
                if archivo:
                    if archivo not in nombres:
                        nombres[archivo] = f"guion{len(nombres)}"
                        pagina.insert_font(fontname=nombres[archivo], fontfile=archivo)
                    nombre = nombres[archivo]
                else:
                    nombre = "tiro"
                r, g, b = (c["color"] >> 16) & 255, (c["color"] >> 8) & 255, c["color"] & 255
                pagina.insert_text((c["x"], c["y"]), GUION, fontname=nombre, fontsize=c["tamano"],
                                   color=(r / 255, g / 255, b / 255))
                total += 1
        if total:
            temporal = pdf.with_suffix(".guiones.pdf")
            doc.save(temporal, garbage=3, deflate=True)
    if total:
        temporal.replace(pdf)
        log.info("Palabras partidas sin guion: %d (guion añadido).", total)
    return total
