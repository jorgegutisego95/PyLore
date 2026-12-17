"""Páginas escaneadas: OCR, traducción y la página rehecha con el mismo fondo.

Antes se pasaba el PDF entero a BabelDOC en su modo OCR, y eso estropeaba todo el documento:
quitaba las negritas y cursivas de TODAS las páginas, ponía un recuadro blanco detrás de cada texto
traducido y traducía también portadas, mapas e ilustraciones (con rótulos inventados por el OCR).

Ahora BabelDOC solo traduce el texto real del PDF, y PyLore se ocupa aparte de las páginas
escaneadas, después de cada tramo:

1. **Qué páginas.** Solo las que casi no tienen texto, son una imagen y cuyo OCR da una página de
   texto de verdad (varias líneas de prosa). La portada, los mapas, las ilustraciones y las páginas
   con cuatro rótulos se dejan como están (su texto, si se quiere, lo traduce la opción de imágenes).
2. **Párrafos.** Las líneas reconocidas se juntan en párrafos (misma columna, sin hueco).
3. **Traducción.** Una petición por tramo con todos los párrafos.
4. **Página nueva.** Se borra el texto original de la imagen rellenando con el fondo que lo rodea
   (*inpainting*, OpenCV) y se escribe la traducción en su sitio, del color del texto original.
"""

from __future__ import annotations

import io
import json
import logging
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from . import layout

log = logging.getLogger(__name__)

ESCALA = 2.0  # ~144 ppp para el OCR y para la imagen limpia
MIN_CARACTERES_TEXTO = 50  # con más texto real, la página no es escaneada
MIN_LINEAS = 6
MIN_PALABRAS_PROSA = 30
PROPORCION_LINEAS_LARGAS = 0.5  # parte de las líneas con 3 palabras o más
CONFIANZA_MINIMA = 0.6
REDUCCION_MAXIMA = 0.6
_RE_PROSA = re.compile(r"\b[a-záéíóúñàèçäöüß]{3,}\b", re.IGNORECASE)


@dataclass
class Linea:
    caja: tuple[float, float, float, float]  # en puntos del PDF
    texto: str


@dataclass
class Parrafo:
    caja: tuple[float, float, float, float]
    texto: str
    alto_linea: float  # alto típico de sus líneas, en puntos
    lineas: list[tuple[float, float, float, float]] = field(default_factory=list)
    centrado: bool = False


@dataclass
class PaginaEscaneada:
    numero: int  # base 1, en el original
    parrafos: list[Parrafo]

    def clave(self, i: int) -> str:
        return f"{self.numero}:{i}"


# ─── Qué páginas ──────────────────────────────────────────────────────────────────────────────
def es_imagen(pagina: pymupdf.Page) -> bool:
    """¿La página es (casi) solo una imagen, sin texto real?"""
    if len(pagina.get_text("text").strip()) >= MIN_CARACTERES_TEXTO:
        return False
    total = pagina.rect.width * pagina.rect.height
    cubierta = sum((pymupdf.Rect(i["bbox"]) & pagina.rect).get_area() for i in pagina.get_image_info())
    return cubierta >= total * 0.5


def leer(pagina: pymupdf.Page, motor) -> list[Linea]:
    """Líneas que reconoce el OCR (con confianza suficiente), en puntos del PDF."""
    pix = pagina.get_pixmap(matrix=pymupdf.Matrix(ESCALA, ESCALA), alpha=False)
    resultado = motor(pix.tobytes("png"))
    cajas, textos = getattr(resultado, "boxes", None), getattr(resultado, "txts", None)
    if cajas is None or textos is None:
        return []
    puntuaciones = getattr(resultado, "scores", None) or [1.0] * len(textos)
    lineas = []
    for caja, texto, puntuacion in zip(cajas, textos, puntuaciones, strict=False):
        texto = (texto or "").strip()
        if not texto or float(puntuacion) < CONFIANZA_MINIMA:
            continue
        xs = [float(p[0]) / ESCALA for p in caja]
        ys = [float(p[1]) / ESCALA for p in caja]
        lineas.append(Linea((min(xs), min(ys), max(xs), max(ys)), texto))
    return lineas


def es_pagina_de_texto(lineas: list[Linea]) -> bool:
    """¿Lo reconocido es una página de texto (prosa), y no los rótulos de un mapa o una portada?"""
    if len(lineas) < MIN_LINEAS:
        return False
    largas = sum(1 for ln in lineas if len(ln.texto.split()) >= 3)
    prosa = sum(len(_RE_PROSA.findall(ln.texto)) for ln in lineas)
    return prosa >= MIN_PALABRAS_PROSA and largas >= len(lineas) * PROPORCION_LINEAS_LARGAS


# ─── Párrafos ─────────────────────────────────────────────────────────────────────────────────
def _unir_texto(previo: str, siguiente: str) -> str:
    if re.search(r"\w-$", previo) and siguiente[:1].islower():
        return previo[:-1] + siguiente  # «adven-» + «ture» → «adventure»
    return f"{previo} {siguiente}"


def parrafos(lineas: list[Linea]) -> list[Parrafo]:
    """Junta las líneas en párrafos: misma columna (mismo margen izquierdo, más o menos) y sin un
    hueco mayor que media línea. Se recorren por columnas, de izquierda a derecha."""
    if not lineas:
        return []
    alto = statistics.median(ln.caja[3] - ln.caja[1] for ln in lineas)
    # Columnas: se agrupan por el margen izquierdo de cada línea.
    ordenadas = sorted(lineas, key=lambda ln: ln.caja[0])
    columnas: list[list[Linea]] = []
    for ln in ordenadas:
        for col in columnas:
            if abs(statistics.median(x.caja[0] for x in col) - ln.caja[0]) < alto * 3:
                col.append(ln)
                break
        else:
            columnas.append([ln])
    salida: list[Parrafo] = []
    for col in sorted(columnas, key=lambda c: min(x.caja[0] for x in c)):
        derecha = max(x.caja[2] for x in col)
        actual: list[Linea] = []
        for ln in sorted(col, key=lambda x: x.caja[1]):
            if actual:
                previo = actual[-1]
                hueco = ln.caja[1] - previo.caja[3]
                mismo_tamano = abs((ln.caja[3] - ln.caja[1]) - (previo.caja[3] - previo.caja[1])) < alto * 0.4
                # Fin de párrafo sin hueco: la línea anterior acaba una frase y no llega al margen derecho.
                fin_de_parrafo = previo.texto.rstrip()[-1:] in ".:!?»\"”)" and previo.caja[2] < derecha - alto * 2
                if hueco > alto * 0.6 or not mismo_tamano or fin_de_parrafo:
                    salida.append(_cerrar(actual))
                    actual = []
            actual.append(ln)
        if actual:
            salida.append(_cerrar(actual))
    return salida


def _cerrar(lineas: list[Linea]) -> Parrafo:
    texto = lineas[0].texto
    for ln in lineas[1:]:
        texto = _unir_texto(texto, ln.texto)
    caja = pymupdf.Rect(lineas[0].caja)
    for ln in lineas[1:]:
        caja |= pymupdf.Rect(ln.caja)
    alto = statistics.median(ln.caja[3] - ln.caja[1] for ln in lineas)
    # Centrado: los centros de las líneas coinciden y alguna no ocupa todo el ancho (un título).
    centros = [(ln.caja[0] + ln.caja[2]) / 2 for ln in lineas]
    estrechas = any(ln.caja[2] - ln.caja[0] < caja.width - alto * 2 for ln in lineas)
    centrado = max(centros) - min(centros) < alto * 0.8 and (estrechas or len(lineas) == 1) and caja.width < 400
    return Parrafo(tuple(round(v, 2) for v in caja), texto, alto, [ln.caja for ln in lineas], centrado)


def candidatas(pdf: Path, paginas: list[int]) -> list[int]:
    """Páginas que son una imagen sin texto (sin pasar el OCR todavía: es rápido)."""
    with pymupdf.open(pdf) as doc:
        return [n for n in paginas if 1 <= n <= doc.page_count and es_imagen(doc[n - 1])]


def analizar(pdf: Path, paginas: list[int], motor, excluir: set[int] | None = None, parar=None,
             al_pagina=None) -> list[PaginaEscaneada]:
    """Páginas escaneadas de `paginas` con sus párrafos (las demás no se tocan)."""
    salida = []
    with pymupdf.open(pdf) as doc:
        for i, n in enumerate(paginas, 1):
            if parar is not None and parar.is_set():
                raise InterruptedError("OCR cancelado")
            if al_pagina is not None:
                al_pagina(i, len(paginas))
            if not 1 <= n <= doc.page_count or n in (excluir or set()):
                continue
            pagina = doc[n - 1]
            if not es_imagen(pagina):
                continue
            lineas = leer(pagina, motor)
            if not es_pagina_de_texto(lineas):
                log.info("Página %d: imagen sin texto corrido (portada, mapa o ilustración); no se traduce.", n)
                continue
            salida.append(PaginaEscaneada(n, parrafos(lineas)))
            log.info("Página %d: escaneada, %d líneas en %d párrafos.", n, len(lineas), len(salida[-1].parrafos))
    return salida


# ─── Traducción ───────────────────────────────────────────────────────────────────────────────
def prompt_traduccion(paginas: list[PaginaEscaneada], nombre_destino: str) -> str:
    entradas = [{"id": p.clave(i), "input": par.texto} for p in paginas for i, par in enumerate(p.parrafos)]
    return (
        f"Translate each item's 'input' into {nombre_destino}, following all the rules above. The items are the "
        "paragraphs of scanned pages, read by OCR: silently fix obvious OCR mistakes (a broken word, «l» for «1», a "
        "stray symbol) and translate each paragraph completely. "
        'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def leer_traducciones(respuesta: str, paginas: list[PaginaEscaneada]) -> dict[str, str]:
    validos = {p.clave(i) for p in paginas for i in range(len(p.parrafos))}
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return {}
    return {d["id"]: d["output"].strip() for d in (datos if isinstance(datos, list) else [])
            if isinstance(d, dict) and d.get("id") in validos and isinstance(d.get("output"), str) and d["output"].strip()}


# ─── Página nueva ─────────────────────────────────────────────────────────────────────────────
def borrar_texto(imagen, cajas_px: list[tuple[int, int, int, int]]):
    """Borra el texto de esas cajas (en píxeles) rellenando con el fondo que lo rodea (inpainting).
    Devuelve la imagen limpia (RGB, NumPy) y el color típico de las letras que había."""
    import cv2
    import numpy as np

    gris = cv2.cvtColor(imagen, cv2.COLOR_RGB2GRAY)
    mascara = np.zeros(gris.shape, dtype=np.uint8)
    colores = []
    for x0, y0, x1, y1 in cajas_px:
        x0, y0 = max(0, x0 - 2), max(0, y0 - 2)
        x1, y1 = min(gris.shape[1], x1 + 2), min(gris.shape[0], y1 + 2)
        if x1 <= x0 or y1 <= y0:
            continue
        # Letras: los píxeles que se separan del fondo (Otsu decide el umbral en cada línea).
        _, tinta = cv2.threshold(gris[y0:y1, x0:x1], 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        if np.count_nonzero(tinta) > tinta.size * 0.6:  # texto claro sobre fondo oscuro
            tinta = 255 - tinta
        mascara[y0:y1, x0:x1] |= tinta
        seleccion = imagen[y0:y1, x0:x1][tinta > 0]
        if len(seleccion):
            colores.append(np.median(seleccion, axis=0))
    mascara = cv2.dilate(mascara, np.ones((3, 3), np.uint8), iterations=2)
    limpia = cv2.inpaint(imagen, mascara, 5, cv2.INPAINT_TELEA)
    color = tuple(int(c) for c in np.median(np.array(colores), axis=0)) if colores else (0, 0, 0)
    return limpia, color


def a_png(imagen) -> bytes:
    import cv2

    _ok, png = cv2.imencode(".png", cv2.cvtColor(imagen, cv2.COLOR_RGB2BGR))
    return png.tobytes()


def imagen_limpia(pagina: pymupdf.Page, parrafos_: list[Parrafo]) -> tuple[bytes, tuple[int, int, int]]:
    """La página como imagen sin el texto de esos párrafos (rellenado con su fondo) y el color típico
    del texto que había (para escribir la traducción del mismo color)."""
    import numpy as np

    pix = pagina.get_pixmap(matrix=pymupdf.Matrix(ESCALA, ESCALA), alpha=False)
    imagen = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()
    cajas = [tuple(int(round(v * ESCALA)) for v in caja) for par in parrafos_ for caja in par.lineas]
    limpia, color = borrar_texto(imagen, cajas)
    return a_png(limpia), color


def _html(texto: str, tamano: float, color: tuple[int, int, int], css: str, alineacion: str) -> str:
    import html

    r, g, b = color
    familia = "pylore, serif" if css else "serif"
    return (f"<style>body {{ margin: 0; padding: 0; }} {css}</style><p style=\"font-family: {familia}; "
            f"font-size: {tamano:.2f}px; text-align: {alineacion}; margin: 0; line-height: 1.15; "
            f"color: rgb({r},{g},{b});\">{html.escape(texto)}</p>")


def rehacer_pagina(pagina: pymupdf.Page, parrafos_: list[Parrafo], traducciones: list[str | None]) -> pymupdf.Document:
    """Documento de una página: la imagen limpia y los párrafos traducidos en su sitio. Un párrafo sin
    traducción se queda con su texto original (no se borra de la imagen)."""
    hechos = [(par, t) for par, t in zip(parrafos_, traducciones, strict=True) if t]
    png, color = imagen_limpia(pagina, [par for par, _t in hechos])
    nuevo = pymupdf.open()
    destino = nuevo.new_page(width=pagina.rect.width, height=pagina.rect.height)
    destino.insert_image(destino.rect, stream=png)
    carpeta, css = layout._fuentes_noto("Serif")
    memoria = io.BytesIO()
    escritor = pymupdf.DocumentWriter(memoria)
    dispositivo = escritor.begin_page(destino.rect)
    for par, texto in hechos:
        caja = pymupdf.Rect(par.caja)
        # El tamaño de letra sale del alto de las líneas reconocidas (que incluye ascendentes y descendentes).
        base = max(5.0, par.alto_linea * 0.82)
        alineacion = "center" if par.centrado else ("justify" if len(par.lineas) > 2 else "left")
        caja_final = caja + (0, 0, 2, par.alto_linea * 0.5)
        t = base
        while t > base * REDUCCION_MAXIMA and not layout.cabe(_html(texto, t, color, css, alineacion), [caja_final], carpeta):
            t -= 0.25
        historia = layout.crear_historia(_html(texto, t, color, css, alineacion), carpeta)
        historia.place(caja_final)
        historia.draw(dispositivo)
    escritor.end_page()
    escritor.close()
    with pymupdf.open("pdf", memoria.getvalue()) as texto_pdf:
        destino.show_pdf_page(destino.rect, texto_pdf, 0)
    return nuevo


def sustituir(mono: Path, original: Path, indices: dict[int, int], paginas: list[PaginaEscaneada],
              traducciones: dict[str, str]) -> int:
    """Rehace en `mono` las páginas escaneadas traducidas. `indices`: página del original → índice en
    `mono` (base 0). Devuelve cuántas páginas ha rehecho."""
    hechas = 0
    with pymupdf.open(mono) as doc, pymupdf.open(original) as orig:
        for p in paginas:
            i = indices.get(p.numero)
            if i is None or i >= doc.page_count:
                continue
            textos = [traducciones.get(p.clave(k)) for k in range(len(p.parrafos))]
            if not any(textos):
                continue
            with rehacer_pagina(orig[p.numero - 1], p.parrafos, textos) as nueva:
                doc.delete_page(i)
                doc.insert_pdf(nueva, start_at=i)
            hechas += 1
        if hechas:
            temporal = mono.with_name(mono.name + ".scanned.tmp")
            doc.save(temporal, garbage=4, deflate=True)
    if hechas:
        temporal.replace(mono)
        log.info("Páginas escaneadas traducidas y rehechas: %d.", hechas)
    return hechas


def guardar(paginas: list[PaginaEscaneada], ruta: Path) -> None:
    ruta.write_text(json.dumps([{"numero": p.numero, "parrafos": [vars(x) for x in p.parrafos]} for p in paginas],
                               ensure_ascii=False), encoding="utf-8")


def cargar(ruta: Path) -> list[PaginaEscaneada] | None:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return [PaginaEscaneada(int(d["numero"]), [Parrafo(tuple(x["caja"]), x["texto"], float(x["alto_linea"]),
                                                           [tuple(c) for c in x["lineas"]], bool(x.get("centrado")))
                                                   for x in d["parrafos"]])
                for d in datos]
    except (OSError, ValueError, KeyError, TypeError):
        return None
