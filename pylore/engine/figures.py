"""Texto de mapas, portadas e ilustraciones: se deja como en el original.

BabelDOC traduce también los rótulos de un mapa o el título de una portada, y al volver a escribirlos
con su letra los descoloca (rótulos encima de otros, en otro tamaño, fuera de su sitio). PyLore los
protege como hace con las tablas: antes de traducir, quita ese texto de la copia que recibe BabelDOC y,
después de cada tramo, vuelve a poner encima exactamente lo que había en el original en esas zonas.

Se protege, con criterio prudente para no dejar sin traducir texto normal:
- la portada (primera página) cuando la ocupa una imagen grande: el texto que va encima;
- las páginas que son sobre todo una imagen (un mapa, una hoja para los jugadores) y cuyo texto son
  casi solo rótulos cortos;
- los números de llamada dentro de un círculo o una placa («①» de una leyenda, «13» sobre una carta),
  salvo los que van dentro de una frase (esos los compone `iconos`).

Al reponer una zona se pega solo lo que la toca: la página original recortada traería, invisibles, el
texto, las imágenes y los dibujos de toda la página (una vez por zona).
"""

from __future__ import annotations

import json
import logging
import re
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


def numeros_en_insignias(pagina: pymupdf.Page) -> list[pymupdf.Rect]:
    """Números de llamada dentro de un círculo o una placa («①», «13» sobre una carta). Se dejan como en el
    original: si BabelDOC los ve, los pega al título de al lado («1Área de descarte») y el párrafo se
    compone desde el círculo, tapándolo o con el número en otra línea."""
    from . import tables

    insignias = tables._insignias(pagina)
    if not insignias:
        return []
    salida = []
    lineas = [ln for bloque in pagina.get_text("dict")["blocks"] for ln in bloque.get("lines", [])]
    texto = [pymupdf.Rect(ln["bbox"]) for ln in lineas
             if "".join(sp["text"] for sp in ln["spans"]).strip() and not _RE_SOLO_LLAMADA.fullmatch(tables._texto(ln))]
    for ln in lineas:
        llamada = tables.llamada_inicial(ln, insignias)
        if llamada is None:
            continue
        caja = pymupdf.Rect(llamada["bbox"])
        forma = min((r for r in insignias if _centro(caja) in r), key=_area)
        # Una frase que llega hasta el círculo (o lo atraviesa) en su mismo renglón: es un icono dentro del
        # texto («give the player ① Trophies»), que compone el paso de iconos; no una llamada de leyenda.
        if any(_llega_hasta(r, forma) for r in texto):
            continue
        zona = (forma | caja) + (-MARGEN / 2, -MARGEN / 2, MARGEN / 2, MARGEN / 2)
        # «10 Player 2 Draw Area» va en una línea: la zona no alcanza el título que sigue al número.
        siguientes = [sp["bbox"][0] for sp in ln["spans"] if sp is not llamada and sp["text"].strip() and sp["bbox"][0] >= caja.x1 - 0.5]
        if siguientes:
            zona.x1 = max(forma.x1, min(zona.x1, min(siguientes) - 0.5))
        salida.append(zona)
    return salida


_RE_SOLO_LLAMADA = re.compile(r"\d{1,3}|[A-Z]")


def _llega_hasta(texto: pymupdf.Rect, forma: pymupdf.Rect) -> bool:
    """¿Empieza `texto` antes de `forma` y llega hasta ella (a un espacio, o pasando por encima), en su mismo
    renglón? Un número de una ilustración junto a una columna de texto queda más lejos."""
    solape = min(texto.y1, forma.y1) - max(texto.y0, forma.y0)
    return solape >= forma.height * 0.4 and texto.x0 < forma.x0 - 1 and texto.x1 >= forma.x0 - 3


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
            cajas += [c for c in numeros_en_insignias(fuente[n - 1]) if not any(r.contains(c) for r in cajas)]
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
    log.info("Texto de mapas, portadas, ilustraciones y números en círculo que se deja como en el original: págs. %s.",
             ", ".join(map(str, protegidas)))
    return protegidas


def guardar(protegidas: dict[int, list[list[float]]], ruta: Path) -> None:
    ruta.write_text(json.dumps({str(k): v for k, v in protegidas.items()}), encoding="utf-8")


def cargar(ruta: Path) -> dict[int, list[list[float]]]:
    try:
        return {int(k): v for k, v in json.loads(ruta.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def _solo_zona(orig: pymupdf.Document, n: int, r: pymupdf.Rect) -> pymupdf.Document:
    """La página `n` (base 1) del original solo con lo que toca `r`. Pegarla recortada mete la página
    entera: fuera del recorte no se ve, pero su texto sigue ahí para quien lo extrae (el rescate lo
    tomaba por párrafos sin traducir y escribía su traducción encima de la de BabelDOC), y sus imágenes
    y dibujos se repetían, invisibles, una vez por zona (un PDF más pesado y más lento de abrir).

    Se quita el texto de fuera, los dibujos que caen enteros fuera y las imágenes que no tocan la zona.
    Lo que pasa por ella (un fondo, una carta) se queda, para que el texto que tapaba siga tapado."""
    copia = pymupdf.open()
    copia.insert_pdf(orig, from_page=n - 1, to_page=n - 1)
    pagina = copia[0]
    t = pagina.rect
    # Bandas que se solapan en las esquinas: un dibujo que cae entero fuera queda dentro de una de ellas.
    # Una a una: con varias a la vez, MuPDF no quita un dibujo que otra banda solo roza.
    for fuera in (pymupdf.Rect(t.x0, t.y0, t.x1, r.y0), pymupdf.Rect(t.x0, r.y1, t.x1, t.y1),
                  pymupdf.Rect(t.x0, t.y0, r.x0, t.y1), pymupdf.Rect(r.x1, t.y0, t.x1, t.y1)):
        if not fuera.is_empty:
            pagina.add_redact_annot(fuera, fill=False)
            pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
    _quitar_imagenes_fuera(copia, pagina, r)
    pagina.clean_contents(sanitize=True)  # sin los recursos que ya nadie usa: si no, se copian igual en cada zona
    return copia


def _recursos(doc: pymupdf.Document, xref: int) -> dict[str, tuple[int, str]]:
    """Imágenes y dibujos agrupados que usa una página o un dibujo agrupado: nombre → (xref, «Image» o «Form»)."""
    tipo, valor = doc.xref_get_key(xref, "Resources/XObject")
    if tipo != "dict":
        return {}
    salida = {}
    for nombre, x in re.findall(r"/([^\s/<>\[\]()]+)\s+(\d+)\s+0\s+R", valor):
        salida[nombre] = (int(x), doc.xref_get_key(int(x), "Subtype")[1].lstrip("/"))
    return salida


def _quitar_do(doc: pymupdf.Document, flujos: list[int], nombres: set[str]) -> None:
    for x in flujos:
        flujo = doc.xref_stream(x)
        nuevo = flujo
        for nombre in nombres:
            nuevo = re.sub(rb"/" + re.escape(nombre.encode()) + rb"\s+Do\b", b"", nuevo)
        if nuevo != flujo:
            doc.update_stream(x, nuevo)


def _quitar_imagenes_fuera(doc: pymupdf.Document, pagina: pymupdf.Page, r: pymupdf.Rect) -> None:
    """Quita las imágenes que no tocan `r` en ninguno de sus sitios (en la página y dentro de sus dibujos
    agrupados, los «Fm0», «Fm1»… de InDesign) y los dibujos agrupados enteros cuya caja no toca la zona
    (llevan imágenes incrustadas, sombras o transparencias, que no tienen nombre propio)."""
    pagina.clean_contents()
    sitios: dict[int, list[pymupdf.Rect]] = {}
    for info in pagina.get_image_info(xrefs=True):
        if info.get("xref"):
            sitios.setdefault(info["xref"], []).append(pymupdf.Rect(info["bbox"]))
    fuera = {x for x, rects in sitios.items() if not any(s.intersects(r) for s in rects)}
    de_pagina = _recursos(doc, pagina.xref)
    quitar = {n for n, (x, tipo) in de_pagina.items() if tipo == "Image" and x in fuera}
    quitar |= _formas_fuera(pagina, r, de_pagina)
    _quitar_do(doc, pagina.get_contents(), quitar)
    pendientes = [x for n, (x, tipo) in de_pagina.items() if tipo == "Form" and n not in quitar]
    vistos: set[int] = set()
    while pendientes:  # dentro de los dibujos agrupados que se quedan (y de los que ellos usan)
        forma = pendientes.pop()
        if forma in vistos:
            continue
        vistos.add(forma)
        recursos = _recursos(doc, forma)
        _quitar_do(doc, [forma], {n for n, (x, tipo) in recursos.items() if tipo == "Image" and x in fuera})
        pendientes += [x for x, tipo in recursos.values() if tipo == "Form"]


def _formas_fuera(pagina: pymupdf.Page, r: pymupdf.Rect, de_pagina: dict[str, tuple[int, str]]) -> set[str]:
    """Nombres de los dibujos agrupados de la página cuya caja no toca `r`. Su caja se calcula con la de
    su definición; si alguna imagen de la página no cae en ninguna de esas cajas ni es de la propia página
    (la página los coloca con otra transformación), no se devuelve ninguno: quitarlos a ciegas podría
    quitar algo de la zona."""
    cajas: dict[str, pymupdf.Rect] = {}
    for _x, nombre, invocador, bbox in pagina.get_xobjects():
        if invocador != 0 or nombre not in de_pagina:
            continue
        cajas[nombre] = pymupdf.Rect(bbox) * pagina.transformation_matrix  # `bbox` ya lleva la /Matrix del dibujo
    if not cajas:
        return set()
    directas = {x for x, tipo in de_pagina.values() if tipo == "Image"}
    for info in pagina.get_image_info(xrefs=True):
        caja = pymupdf.Rect(info["bbox"])
        if any((c + (-1, -1, 1, 1)).contains(caja) for c in cajas.values()):
            continue
        if info.get("xref") not in directas:
            return set()
    return {nombre for nombre, c in cajas.items() if not (c + (-1, -1, 1, 1)).intersects(r)}


def restaurar(mono: Path, original: Path, paginas: list[int], protegidas: dict[int, list[list[float]]]) -> int:
    """Vuelve a poner en `mono` (cuya página i es la `paginas[i]` del original) lo que había en el
    original en las zonas protegidas. Devuelve cuántas páginas ha tocado."""
    hechas = 0
    # BabelDOC deja en su PDF los números de objeto de todo el manual. Si se pegan dos o más zonas en una
    # página así y luego se compacta al guardar, MuPDF pierde recursos de la propia página (su fondo, por
    # ejemplo). Compactarlo antes de pegar lo evita.
    with pymupdf.open(mono) as bruto:
        compacto = bruto.tobytes(garbage=3, deflate=True)
    with pymupdf.open("pdf", compacto) as doc, pymupdf.open(original) as orig:
        tocar = [(i, n, protegidas[n]) for i, n in enumerate(paginas)
                 if protegidas.get(n) and i < doc.page_count and 1 <= n <= orig.page_count]
        # Primero se quita en todas las páginas lo que BabelDOC hubiera escrito en las zonas (no debería
        # haber nada) y después se pega el original. Borrar en una página cuando ya se ha pegado en otra
        # estropea en MuPDF objetos ya pegados (la página 22 del manual del tester perdía un dibujo).
        for i, _n, cajas in tocar:
            for c in cajas:
                doc[i].add_redact_annot(pymupdf.Rect(c))
            doc[i].apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        for i, n, cajas in tocar:
            for c in cajas:
                r = pymupdf.Rect(c)
                with _solo_zona(orig, n, r) as zona:
                    doc[i].show_pdf_page(r, zona, 0, clip=r)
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
