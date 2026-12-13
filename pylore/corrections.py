"""Corregir a mano un párrafo del PDF traducido, sin gastar cuota.

La vista previa pide los párrafos de una página (`parrafos`), la persona edita uno y PyLore lo
recompone en su sitio (`corregir`): borra solo ese texto (las imágenes y los dibujos se quedan), lo
vuelve a escribir con la misma letra, tamaño y color y, si el texto nuevo es más largo, aprovecha el
hueco libre de debajo y, como último recurso, reduce un poco la letra. Después rehace la página
correspondiente del PDF bilingüe con el original y la página corregida.

El texto editado solo admite cursiva, negrita y superíndice: cualquier otra etiqueta (o lo que
pegue el navegador al copiar de una web) se queda en texto plano.
"""

from __future__ import annotations

import html
import logging
import re
import statistics
from html.parser import HTMLParser
from pathlib import Path

import pymupdf

from .engine import layout

log = logging.getLogger(__name__)

REDUCCION_MAXIMA = 0.6  # la letra puede bajar hasta el 60 % antes de dar el texto por imposible
LARGO_MAXIMO = 6000  # caracteres por párrafo


class TextoNoCabe(ValueError):
    """El texto corregido no cabe en el hueco del párrafo ni reduciendo la letra."""


# ─── HTML permitido ───────────────────────────────────────────────────────────────────────────
_EQUIVALENTES = {"i": "i", "em": "i", "b": "b", "strong": "b", "sup": "sup"}
_BLOQUES = {"br", "div", "p", "li"}


class _Saneador(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self.abiertas: list[str] = []
        self.pila: list[str | None] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _BLOQUES:
            self.partes.append(" ")
        if tag == "br":
            return
        destino = _EQUIVALENTES.get(tag)
        estilo = dict(attrs).get("style") or ""
        if destino is None and re.search(r"font-style:\s*italic", estilo):
            destino = "i"
        elif destino is None and re.search(r"font-weight:\s*(bold|[6-9]00)", estilo):
            destino = "b"
        self.pila.append(destino)
        if destino:
            self.partes.append(f"<{destino}>")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _BLOQUES:
            self.partes.append(" ")
        if tag == "br" or not self.pila:
            return
        destino = self.pila.pop()
        if destino:
            self.partes.append(f"</{destino}>")

    def handle_data(self, data):
        self.partes.append(html.escape(layout._RE_CONTROL.sub("", data), quote=False))


def sanear(texto_html: str) -> str:
    """HTML del editor → HTML con solo <i>, <b> y <sup>, bien cerrado y sin espacios de más."""
    s = _Saneador()
    s.feed(texto_html or "")
    s.close()
    while s.pila:
        destino = s.pila.pop()
        if destino:
            s.partes.append(f"</{destino}>")
    salida = "".join(s.partes).replace(" ", " ")
    for etiqueta in ("i", "b", "sup"):
        salida = re.sub(rf"<{etiqueta}>(\s*)</{etiqueta}>", r"\1", salida)
        salida = salida.replace(f"</{etiqueta}><{etiqueta}>", "")
    return re.sub(r"\s+", " ", salida).strip()


def texto_plano(texto_html: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", texto_html))


# ─── Párrafos de una página ───────────────────────────────────────────────────────────────────
def _parrafos(pagina: pymupdf.Page) -> list[list[dict]]:
    return [p for bloque in layout._lineas(pagina) for p in layout._parrafos_del_bloque(bloque)
            if any(c["c"].strip() for ln in p for s in ln["spans"] for c in s["chars"])]


def _caja(lineas: list[dict]) -> pymupdf.Rect:
    caja = pymupdf.Rect(lineas[0]["bbox"])
    for ln in lineas[1:]:
        caja |= pymupdf.Rect(ln["bbox"])
    return caja


def parrafos(pdf: Path, numero: int) -> dict:
    """Tamaño de la página `numero` (base 1) y sus párrafos, con su recuadro (en puntos) y su texto
    en HTML."""
    with pymupdf.open(pdf) as doc:
        if not 1 <= numero <= doc.page_count:
            raise ValueError("Esa página no existe.")
        pagina = doc[numero - 1]
        salida = []
        for lineas in _parrafos(pagina):
            if any(abs(ln["dir"][1]) > 0.01 for ln in lineas):
                continue  # texto girado: no se edita
            caja = _caja(lineas)
            spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
            salida.append({
                "caja": [round(v, 2) for v in caja],
                "html": layout._html_parrafo(lineas, set()),
                "tamano": round(statistics.median(s["size"] for s in spans), 2),
            })
        return {"ancho": pagina.rect.width, "alto": pagina.rect.height, "parrafos": salida}


# ─── Corrección ───────────────────────────────────────────────────────────────────────────────
def _parrafo_en(pagina: pymupdf.Page, caja: pymupdf.Rect) -> list[dict] | None:
    """El párrafo de la página cuyo recuadro coincide (casi) con `caja`."""
    mejor, solape = None, 0.0
    for lineas in _parrafos(pagina):
        r = _caja(lineas)
        comun = (r & caja)
        if comun.is_empty:
            continue
        proporcion = comun.width * comun.height / max(1e-6, max(r.width * r.height, caja.width * caja.height))
        if proporcion > solape:
            mejor, solape = lineas, proporcion
    return mejor if solape >= 0.6 else None


def _alineacion(lineas: list[dict], caja: pymupdf.Rect, tamano: float) -> str:
    if len(lineas) == 1:
        centro = (lineas[0]["bbox"][0] + lineas[0]["bbox"][2]) / 2
        return "center" if abs(centro - (caja.x0 + caja.x1) / 2) < 1 and caja.width < 200 else "left"
    llenas = sum(1 for ln in lineas[:-1] if caja.x1 - ln["bbox"][2] < tamano * 1.5)
    return "justify" if llenas >= (len(lineas) - 1) * 0.7 else "left"


def lineas_en(pagina: pymupdf.Page, caja: pymupdf.Rect) -> list[dict]:
    """Líneas horizontales de la página cuyo centro cae dentro de `caja` (varios párrafos seguidos)."""
    return [ln for b in layout._lineas(pagina) for ln in b
            if abs(ln["dir"][1]) <= 0.01 and caja.contains(pymupdf.Rect(ln["bbox"]).tl + (pymupdf.Rect(ln["bbox"]).br - pymupdf.Rect(ln["bbox"]).tl) * 0.5)]


def corregir_pagina(pagina: pymupdf.Page, caja: pymupdf.Rect, nuevo_html: str, componer=None,
                    reduccion: float = REDUCCION_MAXIMA, varios: bool = False, carpeta: Path | None = None) -> float:
    """Sustituye en `pagina` el párrafo de `caja` por `nuevo_html` (ya saneado). Devuelve el tamaño de
    letra con el que ha cabido. `componer(tamano, color, css, alineacion)` da el HTML completo cuando no
    es un párrafo corriente (una lista, por ejemplo). Con `varios`, se sustituyen todas las líneas
    dentro de `caja`, aunque sean de varios párrafos."""
    borrar = componer is None and not nuevo_html.strip()  # un párrafo vaciado a mano: solo se borra
    if componer is None:
        def componer(t, color, css, alineacion):
            return layout.html_parrafo(nuevo_html, t, color, css, alineacion=alineacion)
    lineas = (lineas_en(pagina, caja) or None) if varios else _parrafo_en(pagina, caja)
    if lineas is None:
        raise ValueError("No se encuentra ese párrafo en la página (¿ha cambiado?).")
    spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
    caja = _caja(lineas)
    tamano = statistics.median(s["size"] for s in spans)
    color = statistics.mode(s["color"] for s in spans)
    familia = "Sans" if any("Sans" in s["font"] for s in spans) else "Serif"
    carpeta_noto, css = layout._fuentes_noto(familia)
    carpeta = carpeta or carpeta_noto  # otra carpeta si `componer` usa otras fuentes (engine/fonts.py)
    propias = {id(ln) for ln in lineas}
    otras = [_caja([ln]) for b in layout._lineas(pagina) for ln in b if id(ln) not in propias]
    otras += [pymupdf.Rect(im["bbox"]) for im in pagina.get_image_info()]
    otras += [d["rect"] for d in pagina.get_drawings() if d["rect"].width > 2 and d["rect"].height > 2 and not d["rect"].contains(caja)]
    abajo = layout._hueco_debajo(pagina, caja, otras)
    destino = pymupdf.Rect(caja.x0, caja.y0, caja.x1 + 0.5, max(caja.y1 + 1, abajo))
    alineacion = _alineacion(lineas, caja, tamano)
    t = tamano
    while not layout.cabe(componer(t, color, css, alineacion), [destino], carpeta):
        t -= 0.2
        if t < tamano * reduccion:
            raise TextoNoCabe("El texto no cabe en el hueco del párrafo ni reduciendo la letra: acórtalo un poco.")
    for ln in lineas:
        r = pymupdf.Rect(ln["bbox"])
        margen = r.height * 0.25  # las líneas vecinas se solapan un poco: que no se borre ninguna
        pagina.add_redact_annot(pymupdf.Rect(r.x0, r.y0 + margen, r.x1, r.y1 - margen))
    pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    if not borrar:
        layout.dibujar_texto(pagina, componer(t, color, css, alineacion), [destino], carpeta)
    return round(t, 2)


def _guardar_encima(doc: pymupdf.Document, ruta: Path) -> None:
    temporal = ruta.with_name(ruta.name + ".tmp")
    doc.save(temporal, garbage=4, deflate=True)
    doc.close()
    from . import system

    system.reemplazar(temporal, ruta)


def corregir(mono: Path, numero: int, caja: list[float], texto_html: str) -> dict:
    """Corrige el párrafo de `caja` en la página `numero` del PDF traducido y lo guarda."""
    nuevo = sanear(texto_html)
    if len(texto_plano(nuevo)) > LARGO_MAXIMO:
        raise ValueError("El texto es demasiado largo para un párrafo.")
    doc = pymupdf.open(mono)
    try:
        if not 1 <= numero <= doc.page_count:
            raise ValueError("Esa página no existe.")
        tamano = corregir_pagina(doc[numero - 1], pymupdf.Rect(caja), nuevo)
    except Exception:
        doc.close()
        raise
    _guardar_encima(doc, mono)
    log.info("Párrafo corregido a mano en la página %d de %s.", numero, mono.name)
    return {"html": nuevo, "tamano": tamano}


def rehacer_bilingue(bilingue: Path, original: Path, mono: Path, numero: int, hechas: list[int],
                     traduccion_primero: bool = False) -> bool:
    """Vuelve a montar la página `numero` del PDF bilingüe con el original y la página traducida
    (ya corregida). Sirve para los dos diseños: página doble (lado a lado) y páginas alternas."""
    if numero not in hechas:
        return False
    with pymupdf.open(original) as d_o, pymupdf.open(mono) as d_m:
        if numero > d_o.page_count or numero > d_m.page_count:
            return False
        doc = pymupdf.open(bilingue)
        try:
            k = hechas.index(numero)
            ancho = d_o[numero - 1].rect.width
            fuentes = [(d_o, numero - 1), (d_m, numero - 1)]
            if traduccion_primero:
                fuentes.reverse()
            if doc.page_count == len(hechas) and doc[k].rect.width > ancho * 1.5:  # lado a lado
                toc = doc.get_toc(simple=True)
                doble = doc[k].rect
                doc.delete_page(k)
                pagina = doc.new_page(k, width=doble.width, height=doble.height)
                mitad = pagina.rect.width / 2
                for lado, (fuente, i) in enumerate(fuentes):
                    pagina.show_pdf_page(pymupdf.Rect(mitad * lado, 0, mitad * (lado + 1), pagina.rect.height), fuente, i)
            elif doc.page_count == 2 * len(hechas):  # páginas alternas
                toc = doc.get_toc(simple=True)
                indice = 2 * k + (0 if traduccion_primero else 1)
                doc.delete_page(indice)
                doc.insert_pdf(d_m, from_page=numero - 1, to_page=numero - 1, start_at=indice)
            else:
                log.warning("No se reconoce el diseño del bilingüe %s: no se rehace su página %d.", bilingue.name, numero)
                doc.close()
                return False
            if toc:
                doc.set_toc(toc)
        except Exception:
            doc.close()
            raise
        _guardar_encima(doc, bilingue)
    return True
