"""Texto de mapas, portadas e ilustraciones: se deja como en el original.

BabelDOC traduce también los rótulos de un mapa o el título de una portada, y al volver a escribirlos
con su letra los descoloca (rótulos encima de otros, en otro tamaño, fuera de su sitio). PyLore los
protege como hace con las tablas: antes de traducir, quita ese texto de la copia que recibe BabelDOC y,
después de cada tramo, vuelve a poner encima exactamente lo que había en el original en esas zonas.

Se protege, con criterio prudente para no dejar sin traducir texto normal:
- la portada (primera página) cuando la ocupa una imagen grande: el texto que va encima;
- las páginas que son sobre todo una imagen (un mapa, una hoja para los jugadores) y cuyo texto son
  casi solo rótulos cortos.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pymupdf

from . import layout

log = logging.getLogger(__name__)

IMAGEN_GRANDE = 0.5  # parte de la página que ocupa la imagen
ROTULO = 3  # palabras como mucho
PROPORCION_ROTULOS = 0.85
MINIMO_ROTULOS = 4
MARGEN = 1.0
PALABRAS_PORTADA = 60


def _area(r: pymupdf.Rect) -> float:
    return max(0.0, r.width) * max(0.0, r.height)


def _centro(r: pymupdf.Rect) -> pymupdf.Point:
    return (r.tl + r.br) * 0.5


def regiones(pagina: pymupdf.Page, portada: bool = False) -> list[pymupdf.Rect]:
    """Recuadros de las líneas de `pagina` que deben quedarse como en el original."""
    total = _area(pagina.rect)
    grandes = [r for r in (pymupdf.Rect(i["bbox"]) & pagina.rect for i in pagina.get_image_info())
               if _area(r) >= total * IMAGEN_GRANDE]
    if not grandes:
        return []
    lineas = [ln for bloque in layout._lineas(pagina) for ln in bloque if layout._texto(ln).strip()]
    encima = [ln for ln in lineas if any(r.contains(_centro(pymupdf.Rect(ln["bbox"]))) for r in grandes)]
    if not encima:
        return []
    if portada:
        if sum(len(layout._texto(ln).split()) for ln in encima) > PALABRAS_PORTADA:
            return []  # una página de texto sobre una ilustración, no una portada
    else:
        cortas = sum(1 for ln in lineas if len(layout._texto(ln).split()) <= ROTULO)
        if len(encima) < MINIMO_ROTULOS or cortas < len(lineas) * PROPORCION_ROTULOS:
            return []
    return _unir([pymupdf.Rect(ln["bbox"]) + (-MARGEN, -MARGEN, MARGEN, MARGEN) for ln in encima])


def _unir(cajas: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    """Junta los recuadros que se tocan (un rótulo y su sombra son dos líneas superpuestas): cada zona
    se pega una sola vez y su texto no sale repetido."""
    cajas = [pymupdf.Rect(c) for c in cajas]
    unidas = True
    while unidas:
        unidas = False
        for i in range(len(cajas)):
            for j in range(i + 1, len(cajas)):
                if cajas[i].intersects(cajas[j]):
                    cajas[i] |= cajas.pop(j)
                    unidas = True
                    break
            if unidas:
                break
    return cajas


def preparar(pdf: Path, destino: Path, paginas: list[int], original: Path | None = None) -> dict[int, list[list[float]]]:
    """Copia de `pdf` sin el texto protegido (BabelDOC no lo verá). Devuelve {página: [recuadros]};
    vacío (y sin copia) si no hay nada que proteger.

    Las zonas se buscan en `original` (el PDF tal cual) si se da: `pdf` puede venir ya sin el texto de
    tablas y capitales, y una página de reglas sin sus tablas parecía un mapa (solo quedaban rótulos)."""
    protegidas: dict[int, list[list[float]]] = {}
    with pymupdf.open(pdf) as doc, pymupdf.open(original or pdf) as fuente:
        for n in paginas:
            if not 1 <= n <= min(doc.page_count, fuente.page_count):
                continue
            cajas = regiones(fuente[n - 1], portada=n == 1)
            if cajas:
                protegidas[n] = [[round(v, 2) for v in c] for c in cajas]
        if not protegidas:
            return {}
        for n, cajas in protegidas.items():
            pagina = doc[n - 1]
            for c in cajas:
                pagina.add_redact_annot(pymupdf.Rect(c))
            pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        doc.save(destino, garbage=4, deflate=True)
    log.info("Texto de mapas, portadas e ilustraciones que se deja como en el original: págs. %s.",
             ", ".join(map(str, protegidas)))
    return protegidas


def guardar(protegidas: dict[int, list[list[float]]], ruta: Path) -> None:
    ruta.write_text(json.dumps({str(k): v for k, v in protegidas.items()}), encoding="utf-8")


def cargar(ruta: Path) -> dict[int, list[list[float]]]:
    try:
        return {int(k): v for k, v in json.loads(ruta.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def restaurar(mono: Path, original: Path, paginas: list[int], protegidas: dict[int, list[list[float]]]) -> int:
    """Vuelve a poner en `mono` (cuya página i es la `paginas[i]` del original) lo que había en el
    original en las zonas protegidas. Devuelve cuántas páginas ha tocado."""
    hechas = 0
    with pymupdf.open(mono) as doc, pymupdf.open(original) as orig:
        for i, n in enumerate(paginas):
            cajas = protegidas.get(n)
            if not cajas or i >= doc.page_count or not 1 <= n <= orig.page_count:
                continue
            pagina = doc[i]
            # Lo que BabelDOC hubiera escrito ahí (no debería haber nada) se quita antes de pegar el original.
            for c in cajas:
                pagina.add_redact_annot(pymupdf.Rect(c))
            pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            for c in cajas:
                r = pymupdf.Rect(c)
                pagina.show_pdf_page(r, orig, n - 1, clip=r)
            hechas += 1
        if hechas:
            temporal = mono.with_name(mono.name + ".figures.tmp")
            doc.save(temporal, garbage=4, deflate=True)
    if hechas:
        temporal.replace(mono)
    return hechas


def dentro(caja: pymupdf.Rect, cajas: list[list[float]]) -> bool:
    """¿Cae `caja` en una zona protegida? (para no «rescatar» ese texto como si faltara traducirlo)."""
    return any(pymupdf.Rect(c).contains(_centro(caja)) for c in cajas)
