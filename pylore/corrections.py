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
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

import pymupdf

from .engine import layout, lists

log = logging.getLogger(__name__)

REDUCCION_MAXIMA = 0.6  # la letra puede bajar hasta el 60 % antes de dar el texto por imposible
LARGO_MAXIMO = 6000  # caracteres por párrafo


class TextoNoCabe(ValueError):
    """El texto corregido no cabe en el hueco del párrafo ni reduciendo la letra."""


class TamanoNoCabe(TextoNoCabe):
    """El texto no cabe con el tamaño de letra que ha elegido la persona (ese no se reduce solo)."""


FAMILIAS = ("Serif", "Sans")
ALINEACIONES = ("left", "center", "justify", "right")


@dataclass(frozen=True)
class Formato:
    """Lo que la persona cambia del párrafo además del texto. Lo que queda en `None` se conserva."""

    familia: str | None = None
    tamano: float | None = None
    color: int | None = None  # 0xRRGGBB
    alineacion: str | None = None

    @classmethod
    def de_datos(cls, datos: object) -> Formato:
        """Formato a partir de lo que manda la interfaz; lo que no sea válido da `ValueError`."""
        if datos is None:
            return cls()
        if not isinstance(datos, dict):
            raise ValueError("Formato no válido.")
        familia, alineacion = datos.get("familia") or None, datos.get("alineacion") or None
        if familia is not None and familia not in FAMILIAS or alineacion is not None and alineacion not in ALINEACIONES:
            raise ValueError("Formato no válido.")
        tamano = datos.get("tamano")
        if tamano is not None and not (isinstance(tamano, int | float) and 4 <= tamano <= 96):
            raise ValueError("Formato no válido.")
        color = datos.get("color")
        if color is not None:
            if not (isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
                raise ValueError("Formato no válido.")
            color = int(color[1:], 16)
        return cls(familia, float(tamano) if tamano is not None else None, color, alineacion)


# ─── HTML permitido ───────────────────────────────────────────────────────────────────────────
_EQUIVALENTES = {"i": "i", "em": "i", "b": "b", "strong": "b", "sup": "sup"}
_BLOQUES = {"div", "p", "li"}
_RE_TAMANO = re.compile(r"font-size:\s*([0-9]+(?:\.[0-9]+)?)\s*(?:px|pt)")
TAMANO_MINIMO, TAMANO_MAXIMO = 4.0, 96.0


class _Saneador(HTMLParser):
    """Deja solo cursiva, negrita, superíndice, saltos de línea y el tamaño de letra de un trozo."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self.pila: list[str | None] = []

    def _salto(self, solo_si_hay_texto: bool) -> None:
        previa = next((x for x in reversed(self.partes) if x.strip()), "")
        if previa == "<br>" and solo_si_hay_texto:
            return  # el final de un bloque con su <br> ya vale como un solo salto
        if solo_si_hay_texto and not "".join(self.partes).strip():
            return
        self.partes.append("<br>")

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _BLOQUES:
            self._salto(solo_si_hay_texto=True)
        if tag == "br":
            self._salto(solo_si_hay_texto=False)
            return
        destino = _EQUIVALENTES.get(tag)
        estilo = dict(attrs).get("style") or ""
        if destino is None and re.search(r"font-style:\s*italic", estilo):
            destino = "i"
        elif destino is None and re.search(r"font-weight:\s*(bold|[6-9]00)", estilo):
            destino = "b"
        elif destino is None and (m := _RE_TAMANO.search(estilo)):
            tamano = min(TAMANO_MAXIMO, max(TAMANO_MINIMO, float(m[1])))
            destino = f'span style="font-size:{tamano:g}px"'
        self.pila.append(destino)
        if destino:
            self.partes.append(f"<{destino}>")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "br" or not self.pila:
            return
        if tag in _BLOQUES:
            self.partes.append(" ")
        destino = self.pila.pop()
        if destino:
            self.partes.append(f"</{destino.split()[0]}>")

    def handle_data(self, data):
        # En un campo con `white-space: pre-wrap` el navegador escribe el salto de línea como «\n» en el texto.
        for i, trozo in enumerate(re.split(r"\r\n|\r|\n", data)):
            if i:
                self._salto(solo_si_hay_texto=False)
            self.partes.append(html.escape(layout._RE_CONTROL.sub("", trozo), quote=False))


def sanear(texto_html: str) -> str:
    """HTML del editor → HTML con solo <i>, <b>, <sup>, <br> y <span> con tamaño, bien cerrado y sin espacios de más."""
    s = _Saneador()
    s.feed(texto_html or "")
    s.close()
    while s.pila:
        destino = s.pila.pop()
        if destino:
            s.partes.append(f"</{destino.split()[0]}>")
    salida = "".join(s.partes).replace(" ", " ")
    for etiqueta in ("i", "b", "sup"):
        salida = re.sub(rf"<{etiqueta}>(\s*)</{etiqueta}>", r"\1", salida)
        salida = salida.replace(f"</{etiqueta}><{etiqueta}>", "")
    salida = re.sub(r"<span style=\"font-size:[0-9.]+px\">(\s*)</span>", r"\1", salida)
    salida = re.sub(r"\s+", " ", salida)
    salida = re.sub(r"\s*<br>\s*", "<br>", salida)
    salida = re.sub(r"(<br>){3,}", "<br><br>", salida)  # a lo sumo una línea en blanco seguida
    return re.sub(r"^(<br>)+|(<br>)+$", "", salida.strip()).strip()


def texto_plano(texto_html: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", texto_html.replace("<br>", " ")))


# ─── Párrafos de una página ───────────────────────────────────────────────────────────────────
def _unir_misma_fila(bloque: list[dict]) -> list[dict]:
    """Une las «líneas» de un bloque que están en la misma fila. Un texto justificado con huecos grandes
    entre palabras sale de MuPDF como una línea por palabra; sin unirlas, cada palabra pasaba por un
    párrafo distinto y al corregir uno se borraban o se mezclaban los demás."""
    filas: list[dict] = []
    for ln in bloque:
        x0, y0, x1, y1 = ln["bbox"]
        previa = filas[-1] if filas else None
        if (previa is not None and abs(previa["bbox"][1] - y0) < 1 and abs(previa["bbox"][3] - y1) < 1
                and x0 >= previa["bbox"][2] - 1 and previa["dir"] == ln["dir"]):
            previa["bbox"] = (previa["bbox"][0], min(previa["bbox"][1], y0), x1, max(previa["bbox"][3], y1))
            previa["spans"] = [*previa["spans"], *ln["spans"]]
        else:
            filas.append({**ln, "spans": list(ln["spans"])})
    return filas


def _dividir_lista(lineas: list[dict]) -> list[list[dict]]:
    """Un párrafo cuyas líneas abren los pasos 1, 2, 3… seguidos es una lista: cada paso es su propio párrafo.
    Los pasos de una lista separada (engine/lists.py) quedan a menos de medio renglón unos de otros y, leídos
    como un solo párrafo, se recomponían corridos al volver a escribirlos."""
    marcas = [(i, int(m[1])) for i, ln in enumerate(lineas) if (m := lists._RE_INICIO.match(layout._texto(ln)))]
    siguiente = marcas[0][1] if marcas else 0
    seguidas = []
    for i, n in marcas:
        if n == siguiente:
            seguidas.append(i)
            siguiente += 1
    if len(seguidas) < lists.MINIMO_ELEMENTOS:
        return [lineas]
    cortes = [i for i in seguidas if i > 0]
    return [lineas[a:b] for a, b in zip([0, *cortes], [*cortes, len(lineas)], strict=True)]


def _parrafos(pagina: pymupdf.Page) -> list[list[dict]]:
    return [q for bloque in layout._lineas(pagina) for p in layout._parrafos_del_bloque(_unir_misma_fila(bloque))
            for q in _dividir_lista(p) if any(c["c"].strip() for ln in q for s in ln["spans"] for c in s["chars"])]


def _caja(lineas: list[dict]) -> pymupdf.Rect:
    caja = pymupdf.Rect(lineas[0]["bbox"])
    for ln in lineas[1:]:
        caja |= pymupdf.Rect(ln["bbox"])
    return caja


def _estilo(lineas: list[dict], caja: pymupdf.Rect) -> tuple[float, int, str, str]:
    """Tamaño, color, familia (Serif o Sans) y alineación con los que está escrito un párrafo."""
    spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
    tamano = statistics.median(s["size"] for s in spans)
    familia = "Sans" if any("Sans" in s["font"] for s in spans) else "Serif"
    return tamano, statistics.mode(s["color"] for s in spans), familia, _alineacion(lineas, caja, tamano)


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
            tamano, color, familia, alineacion = _estilo(lineas, caja)
            salida.append({
                "caja": [round(v, 2) for v in caja],
                "html": layout._html_parrafo(lineas, set(), tamano_base=tamano),
                "tamano": round(tamano, 2),
                "color": f"#{color & 0xFFFFFF:06x}",
                "familia": familia,
                "alineacion": alineacion,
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
                    reduccion: float = REDUCCION_MAXIMA, varios: bool = False, carpeta: Path | None = None,
                    formato: Formato | None = None) -> float:
    """Sustituye en `pagina` el párrafo de `caja` por `nuevo_html` (ya saneado). Devuelve el tamaño de
    letra con el que ha cabido. `componer(tamano, color, css, alineacion)` da el HTML completo cuando no
    es un párrafo corriente (una lista, por ejemplo). Con `varios`, se sustituyen todas las líneas
    dentro de `caja`, aunque sean de varios párrafos. `formato` cambia letra, tamaño, color o alineación."""
    return _corregir(pagina, caja, nuevo_html, componer, reduccion, varios, carpeta, formato)[0]


def _corregir(pagina: pymupdf.Page, caja: pymupdf.Rect, nuevo_html: str, componer=None,
              reduccion: float = REDUCCION_MAXIMA, varios: bool = False, carpeta: Path | None = None,
              formato: Formato | None = None) -> tuple[float, pymupdf.Rect]:
    """Lo mismo que `corregir_pagina`, y además devuelve el recuadro donde ha quedado escrito el texto."""
    formato = formato or Formato()
    borrar = componer is None and not nuevo_html.strip()  # un párrafo vaciado a mano: solo se borra
    if componer is None:
        def componer(t, color, css, alineacion):
            return layout.html_parrafo(nuevo_html, t, color, css, alineacion=alineacion)
    lineas = (lineas_en(pagina, caja) or None) if varios else _parrafo_en(pagina, caja)
    if lineas is None:
        raise ValueError("No se encuentra ese párrafo en la página (¿ha cambiado?).")
    caja = _caja(lineas)
    tamano, color, familia, alineacion = _estilo(lineas, caja)
    color = formato.color if formato.color is not None else color
    familia = formato.familia or familia
    carpeta_noto, css = layout._fuentes_noto(familia)
    carpeta = carpeta or carpeta_noto  # otra carpeta si `componer` usa otras fuentes (engine/fonts.py)
    propias = {id(ln) for ln in lineas}
    otras = [_caja([ln]) for b in layout._lineas(pagina) for ln in b if id(ln) not in propias]
    otras += [pymupdf.Rect(im["bbox"]) for im in pagina.get_image_info()]
    otras += [d["rect"] for d in pagina.get_drawings() if d["rect"].width > 2 and d["rect"].height > 2 and not d["rect"].contains(caja)]
    abajo = layout._hueco_debajo(pagina, caja, otras)
    destino = pymupdf.Rect(caja.x0, caja.y0, caja.x1 + 0.5, max(caja.y1 + 1, abajo))
    alineacion = formato.alineacion or alineacion
    if formato.tamano is not None:  # el tamaño que se pide no se reduce por detrás: si no cabe, se dice
        t = formato.tamano
        if not layout.cabe(componer(t, color, css, alineacion), [destino], carpeta):
            raise TamanoNoCabe("El texto no cabe con ese tamaño de letra.")
    else:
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
    return round(t, 2), destino


def _guardar_encima(doc: pymupdf.Document, ruta: Path) -> None:
    temporal = ruta.with_name(ruta.name + ".tmp")
    doc.save(temporal, garbage=4, deflate=True)
    doc.close()
    from . import system

    system.reemplazar(temporal, ruta)


def _texto_valido(texto_html: str) -> str:
    nuevo = sanear(texto_html)
    if len(texto_plano(nuevo)) > LARGO_MAXIMO:
        raise ValueError("El texto es demasiado largo para un párrafo.")
    return nuevo


def vista_previa(mono: Path, numero: int, caja: list[float], texto_html: str, formato: Formato | None = None) -> tuple[bytes, float]:
    """Cómo quedaría el párrafo con ese texto y formato: la imagen (PNG) del recuadro donde se escribe y
    el tamaño de letra con el que cabe. Usa la misma composición que `corregir` y no guarda nada."""
    nuevo = _texto_valido(texto_html)
    with pymupdf.open(mono) as doc:
        if not 1 <= numero <= doc.page_count:
            raise ValueError("Esa página no existe.")
        pagina = doc[numero - 1]
        tamano, destino = _corregir(pagina, pymupdf.Rect(caja), nuevo, formato=formato)
        zona = ((pymupdf.Rect(caja) | destino) + (-6, -6, 6, 6)) & pagina.rect
        return pagina.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=zona, alpha=False).tobytes("png"), tamano


def corregir(mono: Path, numero: int, caja: list[float], texto_html: str, formato: Formato | None = None) -> dict:
    """Corrige el párrafo de `caja` en la página `numero` del PDF traducido y lo guarda."""
    nuevo = _texto_valido(texto_html)
    doc = pymupdf.open(mono)
    try:
        if not 1 <= numero <= doc.page_count:
            raise ValueError("Esa página no existe.")
        tamano = corregir_pagina(doc[numero - 1], pymupdf.Rect(caja), nuevo, formato=formato)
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
