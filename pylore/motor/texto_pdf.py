"""Utilidades para leer párrafos de un PDF y componer texto traducido en su sitio.

Las usan los pasos que PyLore hace por su cuenta, fuera de BabelDOC (capitales decorativas y tablas
sin bordes): leer líneas con sus estilos, pasarlas a HTML (<i>, <b>) y componer HTML dentro de unas
cajas con la misma letra que BabelDOC (Noto Serif), ajustando el tamaño si no cabe.
"""

from __future__ import annotations

import html
import io
import re
import statistics
from pathlib import Path

import pymupdf


def lineas(pagina: pymupdf.Page) -> list[dict]:
    """Líneas de la página con el número de bloque al que pertenecen (el PDF agrupa en un bloque
    las líneas de un mismo párrafo)."""
    return [dict(linea, bloque=i) for i, b in enumerate(pagina.get_text("dict")["blocks"]) for linea in b.get("lines", [])]


def tamano_habitual(lineas: list[dict]) -> float:
    tamanos = [round(s["size"], 1) for ln in lineas for s in ln["spans"] if len(s["text"].strip()) > 3]
    return statistics.median(tamanos) if tamanos else 10.0


def estilo(span: dict) -> tuple[bool, bool]:
    nombre = span["font"].lower()
    cursiva = bool(span["flags"] & 2) or "italic" in nombre or "oblique" in nombre or nombre.endswith("-it")
    negrita = bool(span["flags"] & 16) or "bold" in nombre
    return cursiva, negrita


def a_html(lineas: list[dict]) -> str:
    """Líneas del párrafo → HTML con <i>/<b>; une las palabras partidas con guion a final de línea."""
    partes = []
    for ln in lineas:
        texto_linea = []
        for sp in ln["spans"]:
            texto = html.escape(sp["text"])
            cursiva, negrita = estilo(sp)
            if cursiva:
                texto = f"<i>{texto}</i>"
            if negrita:
                texto = f"<b>{texto}</b>"
            texto_linea.append(texto)
        partes.append("".join(texto_linea).strip())
    unido = ""
    for parte in partes:
        if re.search(r"\w-(</[ib]>)?$", unido):  # «charac-» + «ters» → «characters»
            unido = re.sub(r"-(</[ib]>)?$", r"\1", unido) + parte
        else:
            unido = f"{unido} {parte}" if unido else parte
    return re.sub(r"\s+", " ", unido).strip()


def fuentes_serif() -> tuple[Path | None, str]:
    """Carpeta y CSS @font-face de Noto Serif (la letra que usa BabelDOC), si está en su caché."""
    try:
        from babeldoc.assets.assets import get_font_and_metadata

        archivos = {estilo: Path(get_font_and_metadata(f"NotoSerif-{estilo}.ttf")[0])
                    for estilo in ("Regular", "Italic", "Bold", "BoldItalic")}
    except Exception:  # noqa: BLE001 - sin ellas se usa la serif interna de MuPDF
        return None, ""
    css = "".join(
        f"@font-face {{font-family: pylore; src: url({a.name}); font-style: {'italic' if 'Italic' in e else 'normal'}; "
        f"font-weight: {'bold' if 'Bold' in e else 'normal'};}}"
        for e, a in archivos.items()
    )
    return archivos["Regular"].parent, css


def html_parrafo(cuerpo: str, tamano: float, color: int, css_fuentes: str, alineacion: str = "justify") -> str:
    """Párrafo HTML con la letra de la página. El tamaño va en `px`: en MuPDF, 1 px = 1 punto del PDF
    (con `pt` la letra saldría un 33 % más grande)."""
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    familia = "pylore, serif" if css_fuentes else "serif"
    return (f"<style>body {{ margin: 0; padding: 0; }} {css_fuentes}</style><p style=\"font-family: {familia}; font-size: {tamano:.2f}px; "
            f"text-align: {alineacion}; margin: 0; line-height: 1.2; color: rgb({r},{g},{b});\">{cuerpo}</p>")


def crear_historia(html_texto: str, carpeta: Path | None) -> pymupdf.Story:
    return pymupdf.Story(html=html_texto, archive=pymupdf.Archive(str(carpeta)) if carpeta else None)


def cabe(html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | None) -> bool:
    """¿Cabe el texto entero repartido entre las cajas? (Story solo avanza entre cajas si se dibuja,
    así que se dibuja en un documento desechable.)"""
    escritor = pymupdf.DocumentWriter(io.BytesIO())
    dispositivo = escritor.begin_page(pymupdf.Rect(0, 0, 2000, 3000))
    historia = crear_historia(html_texto, carpeta)
    cabe = False
    for caja in cajas:
        mas, _ = historia.place(caja)
        historia.draw(dispositivo)
        if not mas:
            cabe = True
            break
    escritor.end_page()
    escritor.close()
    return cabe


def dibujar_texto(pagina: pymupdf.Page, html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | None) -> None:
    """Compone el HTML repartido entre las cajas en una página temporal y la superpone (vectorial)."""
    memoria = io.BytesIO()
    escritor = pymupdf.DocumentWriter(memoria)
    dispositivo = escritor.begin_page(pagina.rect)
    historia = crear_historia(html_texto, carpeta)
    for caja in cajas:
        mas, _ = historia.place(caja)
        historia.draw(dispositivo)
        if not mas:
            break
    escritor.end_page()
    escritor.close()
    with pymupdf.open("pdf", memoria.getvalue()) as temporal:
        pagina.show_pdf_page(pagina.rect, temporal, 0)
