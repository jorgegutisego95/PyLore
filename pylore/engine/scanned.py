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
import itertools
import json
import logging
import math
import re
import statistics
from dataclasses import dataclass, field, replace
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
REDUCCION_MAXIMA = 0.6  # hasta aquí se reduce la letra sin más; si aún no cabe, se sigue hasta TAMANO_MINIMO
TAMANO_MINIMO = 4.0
ALTO_ROTULO = 28.0  # puntos: a partir de este alto, la línea es un rótulo
UMBRAL_BORRADO = 24  # sobre fondo liso, cuánto se separa del fondo lo que se borra, sombras incluidas
UMBRAL_ROTULO = 36  # lo mismo en un rótulo sobre un fondo con textura
INCLINACION_MAXIMA = 8.0  # grados
SANGRIA_DE_ICONO = 1.5  # en altos de línea: cuánto se mete un renglón que rodea un dibujo
RENGLON_CORTO = 0.6  # de ancho: dos seguidos así dentro de un párrafo tienen un dibujo al lado
ROTULO_DESDE = 1.6  # veces el alto típico: un rótulo así leído a medias no se toca
NEGRITA_DESDE = 1.2  # grosor del trazo respecto al típico de la página
CONTRASTE_MINIMO = 90  # diferencia de luminosidad entre letra y fondo por debajo de la cual no se lee
LINEAS_PARA_LETRA = 80  # líneas que se comparan para saber si el original tiene remates
_RE_PALABRA = re.compile(r"[^\W\d_]{2,}")
_RE_PALABRA_LARGA = re.compile(r"[^\W\d_]{3,}")
# Comienzo de un párrafo aunque no haya hueco: viñeta, número de lista o rótulo («Location: Mars»).
_RE_ARRANQUE = re.compile(r"^(?:[•▪■◆*–—-]\s|\d{1,2}[.)]\s|(?:[A-ZÁÉÍÓÚ][\w'’-]*)(?: [\w'’-]+){0,2}:\s)")
_RE_PROSA = re.compile(r"\b[a-záéíóúñàèçäöüß]{3,}\b", re.IGNORECASE)


@dataclass
class Linea:
    caja: tuple[float, float, float, float]  # en puntos del PDF
    texto: str
    color: tuple[int, int, int] = (0, 0, 0)
    grosor: float = 0.0  # ancho del trazo / alto de la línea
    negrita: bool = False


@dataclass
class Parrafo:
    caja: tuple[float, float, float, float]
    texto: str
    alto_linea: float  # alto típico de sus líneas, en puntos
    lineas: list[tuple[float, float, float, float]] = field(default_factory=list)
    centrado: bool = False
    color: tuple[int, int, int] = (0, 0, 0)
    negrita: bool = False


@dataclass
class PaginaEscaneada:
    numero: int  # base 1, en el original
    parrafos: list[Parrafo]
    serif: bool = True

    def clave(self, i: int) -> str:
        return f"{self.numero}:{i}"

    def faltan(self, traducciones: dict[str, str]) -> int:
        """Cuántos de sus párrafos siguen sin traducción."""
        return sum(self.clave(i) not in traducciones for i in range(len(self.parrafos)))


# ─── Qué páginas ──────────────────────────────────────────────────────────────────────────────
def es_imagen(pagina: pymupdf.Page) -> bool:
    """¿La página es (casi) solo una imagen, sin texto real?"""
    if len(pagina.get_text("text").strip()) >= MIN_CARACTERES_TEXTO:
        return False
    total = pagina.rect.width * pagina.rect.height
    cubierta = sum((pymupdf.Rect(i["bbox"]) & pagina.rect).get_area() for i in pagina.get_image_info())
    return cubierta >= total * 0.5


def _imagen(pagina: pymupdf.Page):
    """La página como matriz RGB (NumPy) a ESCALA."""
    import numpy as np

    pix = pagina.get_pixmap(matrix=pymupdf.Matrix(ESCALA, ESCALA), alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()


def tinta(imagen, caja_px: tuple[int, int, int, int], umbral_maximo: int | None = None, siempre: bool = False):
    """Las letras de una línea: (máscara dentro de la caja ampliada 2 px, esquina, color). Las letras son lo
    que se separa del fondo que rodea la línea, sea más claro o más oscuro. None si no se distingue nada."""
    import cv2
    import numpy as np

    alto_img, ancho_img = imagen.shape[:2]
    x0, y0, x1, y1 = caja_px
    x0, y0, x1, y1 = max(0, x0 - 2), max(0, y0 - 2), min(ancho_img, x1 + 2), min(alto_img, y1 + 2)
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    ex0, ey0, ex1, ey1 = max(0, x0 - 3), max(0, y0 - 3), min(ancho_img, x1 + 3), min(alto_img, y1 + 3)
    amplio = imagen[ey0:ey1, ex0:ex1].astype(np.int16)
    anillo = np.ones(amplio.shape[:2], dtype=bool)
    anillo[y0 - ey0 : y1 - ey0, x0 - ex0 : x1 - ex0] = False
    borde_exterior = amplio[anillo] if anillo.any() else amplio.reshape(-1, 3)
    fondo = np.median(borde_exterior, axis=0)
    zona = imagen[y0:y1, x0:x1]
    liso = np.percentile(np.abs(borde_exterior - fondo).max(axis=1), 90) < 30
    dentro = np.median(zona.reshape(-1, 3), axis=0)
    if np.abs(dentro - fondo).max() > 60:  # junto al borde de un bocadillo, lo de alrededor no es su fondo
        fondo, liso = dentro, False
    distancia = np.clip(np.abs(zona.astype(np.int16) - fondo).max(axis=2), 0, 255).astype(np.uint8)
    if int(distancia.max()) < 30:
        return None
    umbral, mascara = cv2.threshold(distancia, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if umbral_maximo is not None and (liso or siempre) and umbral > umbral_maximo:
        _, mascara = cv2.threshold(distancia, umbral_maximo, 255, cv2.THRESH_BINARY)
    nucleo = distancia[mascara > 0]
    # El color, del centro del trazo: los bordes suavizados lo aclaran o lo ensucian.
    color = np.median(zona[(mascara > 0) & (distancia >= np.percentile(nucleo, 60))], axis=0)
    return mascara, (x0, y0), tuple(int(c) for c in color)


def _medir(imagen, linea: Linea) -> Linea:
    """Color y grosor del trazo de una línea reconocida."""
    import cv2
    import numpy as np

    letras = tinta(imagen, tuple(int(round(v * ESCALA)) for v in linea.caja))
    if letras is None:
        return linea
    mascara, _origen, color = letras
    unos = (mascara > 0).astype(np.uint8)
    borde = int(unos.sum() - cv2.erode(unos, np.ones((3, 3), np.uint8)).sum())
    grosor = 2 * int(unos.sum()) / borde / mascara.shape[0] if borde else 0.0
    return replace(linea, color=color, grosor=grosor)


def cortada(imagen, linea: Linea, otras: list[Linea] = ()) -> bool:
    """¿Siguen las letras a un lado, fuera de lo reconocido? El OCR ha leído solo parte de un rótulo dibujado
    («CONTENTS» → «ENTS», «HOW TO PLAY» → «HOW TO»): traducir ese trozo lo dejaría roto. Un borde de barra
    o el papel de al lado no cuentan: una letra deja columnas con su color y con el fondo mezclados."""
    import numpy as np

    letras = tinta(imagen, tuple(int(round(v * ESCALA)) for v in linea.caja))
    if letras is None:
        return False
    mascara, (mx, my), color = letras
    propio = imagen[my : my + mascara.shape[0], mx : mx + mascara.shape[1]]
    if (mascara > 0).all():
        return False
    fondo = np.median(propio[mascara == 0], axis=0)
    ocupado = np.zeros(imagen.shape[:2], dtype=bool)
    for otra in otras:
        ox0, oy0, ox1, oy1 = (max(0, int(round(v * ESCALA))) for v in otra.caja)
        ocupado[oy0:oy1, ox0:ox1] = True
    x0, y0, x1, y1 = (int(round(v * ESCALA)) for v in linea.caja)
    ancho = int((y1 - y0) * 2)  # una palabra entera; un número o un icono suelto al lado no llenan tanto
    for a, b in ((x0 - ancho, x0 - 3), (x1 + 3, x1 + ancho)):
        zona = imagen[max(0, y0) : y1, max(0, a) : max(0, b)].astype(np.int16)
        if zona.shape[1] < 3:
            continue
        libre = ~ocupado[max(0, y0) : y1, max(0, a) : max(0, b)]
        es_letra = (np.abs(zona - np.array(color)).max(axis=2) < 70) & libre
        es_fondo = (np.abs(zona - fondo).max(axis=2) < 60) | ~libre
        parte = es_letra.mean(axis=0)
        como_letra = (parte > 0.02) & (parte < 0.8) & ((es_letra | es_fondo).mean(axis=0) > 0.7)
        if como_letra.mean() > 0.4:
            return True
    return False


def _en_trozos(una: Linea, otra: Linea) -> bool:
    """¿Son dos pedazos de un mismo rótulo («CT» y «TIONS» de «ACTIONS»)? Mismo renglón y casi pegados."""
    alto = una.caja[3] - una.caja[1]
    comun = min(una.caja[3], otra.caja[3]) - max(una.caja[1], otra.caja[1])
    hueco = max(una.caja[0], otra.caja[0]) - min(una.caja[2], otra.caja[2])
    return comun > alto * 0.6 and hueco < alto * 0.5


def _sin_rotulos_cortados(imagen, lineas: list[Linea]) -> list[Linea]:
    if not lineas:
        return lineas
    tipico = statistics.median(ln.caja[3] - ln.caja[1] for ln in lineas)
    grandes = [ln for ln in lineas if ln.caja[3] - ln.caja[1] > tipico * ROTULO_DESDE]
    fuera = {id(ln) for ln in grandes
             if any(_en_trozos(ln, otra) for otra in grandes if otra is not ln)
             or cortada(imagen, ln, [o for o in lineas if o is not ln])}
    return [ln for ln in lineas if id(ln) not in fuera]


def _marcar_negritas(lineas: list[Linea]) -> list[Linea]:
    medidas = [ln.grosor for ln in lineas if ln.grosor]
    if not medidas:
        return lineas
    tipico = statistics.median(medidas)
    return [replace(ln, negrita=ln.grosor > tipico * NEGRITA_DESDE) for ln in lineas]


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
        if len(xs) >= 2 and abs(math.degrees(math.atan2(ys[1] - ys[0], xs[1] - xs[0]))) > INCLINACION_MAXIMA:
            continue  # un letrero en perspectiva: la traducción, horizontal, se montaría sobre el dibujo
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


def _juntar_trozos(lineas: list[Linea]) -> list[Linea]:
    """Une los trozos de un mismo renglón que el OCR ha separado (un título en letras grandes). Los números
    sueltos (índices, iconos) se quedan aparte."""
    salida: list[Linea] = []
    for ln in sorted(lineas, key=lambda x: (round(x.caja[1] / 4), x.caja[0])):
        alto = ln.caja[3] - ln.caja[1]
        for i, otra in enumerate(salida):
            comun = min(ln.caja[3], otra.caja[3]) - max(ln.caja[1], otra.caja[1])
            hueco = ln.caja[0] - otra.caja[2]
            if (comun > alto * 0.6 and -alto * 0.5 < hueco < alto * 0.6 and abs(otra.caja[3] - otra.caja[1] - alto) < alto * 0.3
                    and _RE_PALABRA.search(ln.texto) and _RE_PALABRA.search(otra.texto)):
                caja = pymupdf.Rect(otra.caja) | pymupdf.Rect(ln.caja)
                salida[i] = replace(otra, caja=tuple(caja), texto=f"{otra.texto} {ln.texto}")
                break
        else:
            salida.append(ln)
    return salida


_RE_CAMPO = re.compile(r"[^.:]{2,30}:[^.:]{1,30}")


def _sigue(actual: list[Linea], ln: Linea) -> float | None:
    """Si `ln` continúa el párrafo `actual`, el hueco que las separa; si no, None."""
    previo = actual[-1]
    alto, alto_previo = ln.caja[3] - ln.caja[1], previo.caja[3] - previo.caja[1]
    mayor = max(alto, alto_previo)
    hueco = ln.caja[1] - previo.caja[3]
    if not -mayor * 0.5 < hueco <= mayor * 0.6 or abs(alto - alto_previo) > mayor * 0.35:
        return None
    if min(ln.caja[2], previo.caja[2]) <= max(ln.caja[0], previo.caja[0]):  # no comparten columna
        return None
    izquierda = abs(ln.caja[0] - previo.caja[0]) < mayor * 2.5
    centro = abs((ln.caja[0] + ln.caja[2]) - (previo.caja[0] + previo.caja[2])) / 2 < mayor * 1.5
    if not (izquierda or centro):
        return None
    otra_negrita = ln.negrita != previo.negrita and abs(ln.grosor - previo.grosor) > max(ln.grosor, previo.grosor) * 0.15
    if otra_negrita or sum(abs(a - b) for a, b in zip(ln.color, previo.color, strict=True)) > 150:
        return None
    if _RE_ARRANQUE.match(ln.texto):
        return None
    # Título centrado encima de su texto: un solo renglón, mucho más corto y que no empieza donde él.
    if len(actual) == 1 and previo.caja[2] - previo.caja[0] < (ln.caja[2] - ln.caja[0]) * 0.6 and previo.caja[0] - ln.caja[0] > mayor * 3:
        return None
    if len(actual) == 1 and previo.caja[2] - previo.caja[0] < (ln.caja[2] - ln.caja[0]) * 0.25:
        return None  # la palabra de un icono («HUB») encima del texto
    # Un campo suelto («Location: The Moon») encima de su descripción.
    if (len(actual) == 1 and _RE_CAMPO.fullmatch(previo.texto) and ln.texto[:1].isupper()
            and previo.caja[2] - previo.caja[0] < (ln.caja[2] - ln.caja[0]) * 0.6):
        return None
    # Fin de párrafo sin hueco: la línea anterior acaba una frase y no llega al margen derecho.
    derecha = max(x.caja[2] for x in [*actual, ln])
    if previo.texto.rstrip()[-1:] in ".:!?»\"”)" and previo.caja[2] < derecha - mayor * 2 and not centro:
        return None
    return hueco


_RE_REFERENCIA = re.compile(r"(?i)(?:\W*[iìíl|]?p[gq]\.?\s*\d*)+\W*")


_RE_COLA = re.compile(r"\d{1,3}\.")


def _solo_signos(texto: str) -> bool:
    """¿Se queda en la imagen? El glifo de un icono («←O→»), «Pg 11» bajo una casilla o «Qx2»: se entienden
    igual y traducidos se montan con lo de al lado."""
    if _RE_COLA.fullmatch(texto):
        return False  # el final de una frase («…en la página / 39.») va con su párrafo
    if _RE_REFERENCIA.fullmatch(texto):
        return True
    if any(c.isdigit() for c in texto):
        return not _RE_PALABRA_LARGA.search(texto)
    return len(texto) <= 3 and not _RE_PALABRA.search(texto)


def parrafos(lineas: list[Linea]) -> list[Parrafo]:
    """Junta las líneas en párrafos: cada una sigue al párrafo que tiene justo encima, alineado por la
    izquierda o por el centro y con la misma letra. Los que no tienen ni una palabra (números de página,
    cifras de un icono) se descartan: así no se borran del dibujo."""
    abiertos: list[list[Linea]] = []
    utiles = [ln for ln in lineas if not _solo_signos(ln.texto)]
    for ln in sorted(_juntar_trozos(utiles), key=lambda x: (x.caja[1], x.caja[0])):
        opciones = [(hueco, i) for i, p in enumerate(abiertos) if (hueco := _sigue(p, ln)) is not None]
        if opciones:
            abiertos[min(opciones)[1]].append(ln)
        else:
            abiertos.append([ln])
    cerrados = _centrar_sueltos([_cerrar(p) for p in abiertos if any(_RE_PALABRA.search(x.texto) for x in p)])
    # Orden de lectura: por columnas, de arriba abajo.
    return sorted(cerrados, key=lambda p: (round(p.caja[0] / 100), p.caja[1]))


def _centrar_sueltos(parrafos_: list[Parrafo]) -> list[Parrafo]:
    """Un renglón suelto va centrado si su centro coincide con el de un bloque cercano más ancho o más
    estrecho (un título sobre su texto); si no, se alinea a la izquierda."""
    def centrado(par: Parrafo) -> bool:
        x0, y0, x1, y1 = par.caja
        for otro in parrafos_:
            ox0, oy0, ox1, oy1 = otro.caja
            if len(otro.lineas) > 1 and max(oy0 - y1, y0 - oy1) < par.alto_linea * 4:
                if abs((x0 + x1) - (ox0 + ox1)) / 2 < par.alto_linea and abs(x0 - ox0) > par.alto_linea * 2:
                    return True
        return False

    return [replace(par, centrado=True) if len(par.lineas) == 1 and centrado(par) else par for par in parrafos_]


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
    centrado = len(lineas) > 1 and max(centros) - min(centros) < alto * 0.8 and estrechas and (caja.width < 400 or alto > ALTO_ROTULO)
    color = tuple(int(statistics.median(ln.color[i] for ln in lineas)) for i in range(3))
    negrita = sum(ln.negrita for ln in lineas) * 2 > len(lineas)
    return Parrafo(tuple(round(v, 2) for v in caja), texto, alto, [ln.caja for ln in lineas], centrado, color, negrita)


# ─── ¿Letra con remates? ──────────────────────────────────────────────────────────────────────
def _parecido(original, texto: str, fuente: str) -> float:
    """Cuánto se parecen las letras de una línea al mismo texto escrito con `fuente`."""
    import cv2
    import numpy as np

    with pymupdf.open() as doc:
        pagina = doc.new_page(width=1400, height=40)
        pagina.insert_text((5, 28), texto, fontfile=fuente, fontname="f", fontsize=16)
        pix = pagina.get_pixmap(alpha=False, colorspace=pymupdf.csGRAY)
    gris = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    ys, xs = np.nonzero(gris < 160)
    if not len(ys):
        return 0.0
    modelo = (255 - gris[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]).astype(np.float32)
    modelo = cv2.resize(modelo, (original.shape[1], original.shape[0]))
    a, b = cv2.GaussianBlur(original, (3, 3), 0), cv2.GaussianBlur(modelo, (3, 3), 0)
    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0])


def diferencia_de_letra(imagen, linea: Linea) -> float | None:
    """Positivo si la línea se parece más a Noto Serif que a Noto Sans; None si no se puede saber."""
    import numpy as np

    (carpeta_serif, _), (carpeta_sans, _) = layout._fuentes_noto("Serif"), layout._fuentes_noto("Sans")
    letras = tinta(imagen, tuple(int(round(v * ESCALA)) for v in linea.caja))
    if carpeta_serif is None or carpeta_sans is None or letras is None or len(linea.texto) < 25:
        return None
    ys, xs = np.nonzero(letras[0])
    if not len(ys):
        return None
    original = letras[0][ys.min() : ys.max() + 1, xs.min() : xs.max() + 1].astype(np.float32)
    return (_parecido(original, linea.texto, str(carpeta_serif / "NotoSerif-Regular.ttf"))
            - _parecido(original, linea.texto, str(carpeta_sans / "NotoSans-Regular.ttf")))


def candidatas(pdf: Path, paginas: list[int]) -> list[int]:
    """Páginas que son una imagen sin texto (sin pasar el OCR todavía: es rápido)."""
    with pymupdf.open(pdf) as doc:
        return [n for n in paginas if 1 <= n <= doc.page_count and es_imagen(doc[n - 1])]


def analizar(pdf: Path, paginas: list[int], motor, excluir: set[int] | None = None, parar=None,
             al_pagina=None) -> list[PaginaEscaneada]:
    """Páginas escaneadas de `paginas` con sus párrafos (las demás no se tocan)."""
    salida = []
    remates: list[float] = []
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
            imagen = _imagen(pagina)
            lineas = _marcar_negritas(_sin_rotulos_cortados(imagen, [_medir(imagen, ln) for ln in lineas]))
            for ln in lineas:
                if len(remates) >= LINEAS_PARA_LETRA:
                    break
                if not ln.negrita and (dif := diferencia_de_letra(imagen, ln)) is not None:
                    remates.append(dif)
            salida.append(PaginaEscaneada(n, parrafos(lineas)))
            log.info("Página %d: escaneada, %d líneas en %d párrafos.", n, len(lineas), len(salida[-1].parrafos))
    # Una sola letra para todo el documento: línea a línea la comparación falla a menudo, en conjunto no.
    serif = not remates or statistics.mean(remates) > 0
    for pagina_escaneada in salida:
        pagina_escaneada.serif = serif
    return salida


# ─── Traducción ───────────────────────────────────────────────────────────────────────────────
def prompt_traduccion(paginas: list[PaginaEscaneada], nombre_destino: str, hechas: dict[str, str] | None = None) -> str:
    """Petición con los párrafos de `paginas` que aún no están en `hechas`."""
    entradas = [{"id": p.clave(i), "input": par.texto} for p in paginas for i, par in enumerate(p.parrafos)
                if p.clave(i) not in (hechas or {})]
    return (
        f"Translate each item's 'input' into {nombre_destino}, following all the rules above. The items are the "
        "paragraphs of scanned pages, read by OCR: silently fix obvious OCR mistakes (a broken word, «l» for «1», a "
        "stray symbol) and translate each paragraph completely. "
        "OCR often reads «AI» (artificial intelligence) as «Al»: translate it with the usual acronym in "
        f"{nombre_destino}. "
        'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def _objetos(respuesta: str) -> list:
    """Las entradas de la respuesta. El modelo escribe miles de líneas de JSON y a veces una sale mal: en
    ese caso se leen una a una para no perder las demás."""
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    # Visto con Gemini: {"15:1", "output": …}, sin la palabra «id», en todas las entradas de una página.
    texto = re.sub(r'\{\s*"(\d+:\d+)"\s*,\s*"output"', r'{"id": "\1", "output"', texto)
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        decodificador, datos = json.JSONDecoder(), []
        i = texto.find("{")
        while i >= 0:
            try:
                objeto, fin = decodificador.raw_decode(texto, i)
            except json.JSONDecodeError:
                i = texto.find("{", i + 1)
                continue
            datos.append(objeto)
            i = texto.find("{", fin)
    if isinstance(datos, dict):  # a veces envuelve la lista: {"items": [...]}
        datos = next((v for v in datos.values() if isinstance(v, list)), [datos])
    return datos if isinstance(datos, list) else []


def leer_traducciones(respuesta: str, paginas: list[PaginaEscaneada]) -> dict[str, str]:
    validos = {p.clave(i) for p in paginas for i in range(len(p.parrafos))}
    return {d["id"]: d["output"].strip() for d in _objetos(respuesta)
            if isinstance(d, dict) and d.get("id") in validos and isinstance(d.get("output"), str) and d["output"].strip()}


# ─── Página nueva ─────────────────────────────────────────────────────────────────────────────
def borrar_texto(imagen, cajas_px: list[tuple[int, int, int, int]]):
    """Borra el texto de esas cajas (en píxeles) rellenando con el fondo que lo rodea (inpainting).
    Devuelve la imagen limpia (RGB, NumPy)."""
    import cv2
    import numpy as np

    mascara = np.zeros(imagen.shape[:2], dtype=np.uint8)
    for caja in cajas_px:
        alto = caja[3] - caja[1]
        rotulo = alto > ALTO_ROTULO * ESCALA
        if rotulo:  # la inicial de un título sobresale de lo reconocido
            caja = (caja[0] - alto // 2, caja[1] - alto // 8, caja[2] + alto // 8, caja[3] + alto // 8)
        # Sobre un fondo liso se borra todo lo que se distinga: una línea a dos colores dejaba el oscuro. En un
        # rótulo, también sobre textura: sus trazos finos quedaban como fantasmas.
        if letras := tinta(imagen, caja, umbral_maximo=UMBRAL_ROTULO if rotulo else UMBRAL_BORRADO, siempre=rotulo):
            propia, (x0, y0), _color = letras
            mascara[y0 : y0 + propia.shape[0], x0 : x0 + propia.shape[1]] |= propia
    mascara = cv2.dilate(mascara, np.ones((3, 3), np.uint8), iterations=2)
    return cv2.inpaint(imagen, mascara, 5, cv2.INPAINT_TELEA)


def a_jpg(imagen) -> bytes:
    """En PNG cada página rehecha pesaba unas siete veces más que la del original."""
    import cv2

    _ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(imagen, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 90])
    return jpg.tobytes()


def imagen_limpia(pagina: pymupdf.Page, parrafos_: list[Parrafo]):
    """La página como imagen (RGB, NumPy) sin el texto de esos párrafos, rellenado con su fondo."""
    cajas = [tuple(int(round(v * ESCALA)) for v in caja) for par in parrafos_ for caja in par.lineas]
    return borrar_texto(_imagen(pagina), cajas)


def _luz(color) -> float:
    return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]


def color_legible(color: tuple[int, int, int], limpia, caja: pymupdf.Rect) -> tuple[int, int, int]:
    """El color del original, salvo que sobre ese fondo no se lea: entonces negro o blanco."""
    import numpy as np

    x0, y0, x1, y1 = (max(0, int(v * ESCALA)) for v in caja)
    zona = limpia[y0:y1, x0:x1]
    if not zona.size:
        return color
    fondo = _luz(np.median(zona.reshape(-1, 3), axis=0))
    if abs(_luz(color) - fondo) >= CONTRASTE_MINIMO:
        return color
    return (0, 0, 0) if fondo > 128 else (255, 255, 255)


def _liso(limpia, caja: pymupdf.Rect, fondo) -> bool:
    """¿Esa franja de la página es del mismo fondo, sin dibujo encima?"""
    import numpy as np

    x0, y0, x1, y1 = (max(0, int(v * ESCALA)) for v in caja)
    zona = limpia[y0:y1, x0:x1].astype(np.int16)
    return bool(zona.size) and (np.abs(zona - fondo).max(axis=2) < 45).mean() > 0.93


def _crecer(limpia, caja: pymupdf.Rect, lado: str, hasta: float) -> float:
    """Lleva un borde de `caja` hacia `hasta` mientras lo que se añade siga siendo fondo."""
    import numpy as np

    x0, y0, x1, y1 = (max(0, int(v * ESCALA)) for v in caja)
    zona = limpia[y0:y1, x0:x1]
    if not zona.size:
        return getattr(caja, lado)
    fondo = np.median(zona.reshape(-1, 3), axis=0)
    borde, signo = getattr(caja, lado), -1 if lado == "x0" else 1
    while (hasta - borde) * signo > 0:
        siguiente = borde + signo * min(3.0, (hasta - borde) * signo)
        franja = (pymupdf.Rect(caja.x0, borde, caja.x1, siguiente) if lado == "y1"
                  else pymupdf.Rect(min(borde, siguiente), caja.y0, max(borde, siguiente), caja.y1))
        if not _liso(limpia, franja, fondo):
            break
        borde = siguiente
    return borde


def hueco_disponible(par: Parrafo, otros: list[Parrafo], pagina: pymupdf.Rect, limpia=None) -> pymupdf.Rect:
    """La caja del párrafo ampliada hacia abajo (y, si es un renglón suelto, a los lados) sin pisar a otro:
    la traducción suele ocupar más que el original."""
    caja = pymupdf.Rect(par.caja)
    abajo = min(pagina.y1, caja.y1 + par.alto_linea * 1.3)
    izquierda, derecha = caja.x0, caja.x1 + 2
    if len(par.lineas) == 1:
        margen = caja.width * (0.15 if par.centrado else 0.3)
        derecha = min(pagina.x1, caja.x1 + margen)
        izquierda = max(pagina.x0, caja.x0 - margen) if par.centrado else caja.x0
    fin = caja.y1
    for otro in otros:
        o = pymupdf.Rect(otro.caja)
        if o == caja:
            continue
        # Debajo, aunque las cajas reconocidas se toquen («continúa en la página siguiente»).
        if o.x0 < caja.x1 and o.x1 > caja.x0 and o.y0 >= max(caja.y1 - par.alto_linea * 0.6, caja.y0 + par.alto_linea * 0.6):
            abajo, fin = min(abajo, o.y0 - 0.5), min(fin, o.y0 - 0.5)
        if o.y0 < fin and o.y1 > caja.y0:  # al lado
            if o.x0 >= caja.x1:
                derecha = min(derecha, o.x0 - 1)
            elif o.x1 <= caja.x0:
                izquierda = max(izquierda, o.x1 + 1)
    izquierda, derecha, abajo = min(izquierda, caja.x0), max(derecha, caja.x1), max(abajo, fin)
    if limpia is not None:  # sin salirse del bocadillo, la ficha o la columna donde estaba
        abajo = _crecer(limpia, caja, "y1", abajo)
        derecha = _crecer(limpia, caja, "x1", derecha)
        izquierda = _crecer(limpia, caja, "x0", izquierda)
    return pymupdf.Rect(izquierda, caja.y0, derecha, abajo)


def _dibujo_al_lado(limpia, linea, derecha: float) -> bool:
    """¿Hay algo dibujado entre el final de ese renglón y el margen derecho del párrafo (un código QR)?"""
    import numpy as np

    x0, y0, x1, y1 = (max(0, int(v * ESCALA)) for v in linea)
    propio = limpia[y0:y1, x0:x1]
    resto = limpia[y0:y1, x1 + (y1 - y0) // 2:max(0, int(derecha * ESCALA))].astype(np.int16)
    if not propio.size or resto.shape[1] < y1 - y0:
        return False
    fondo = np.median(propio.reshape(-1, 3), axis=0)
    return bool((np.abs(resto - fondo).max(axis=2) > CONTRASTE_MINIMO).mean() > 0.1)


def cajas_de(par: Parrafo, caja: pymupdf.Rect, limpia=None) -> list[pymupdf.Rect]:
    """Las cajas por las que corre el texto. Si el original rodeaba un dibujo (varios renglones seguidos
    metidos por la izquierda o mucho más cortos), la traducción lo rodea igual en vez de pasarle por encima."""
    if par.centrado or len(par.lineas) < 3:
        return [caja]
    izquierda = min(ln[0] for ln in par.lineas)
    ancho = max(ln[2] for ln in par.lineas) - izquierda

    def forma(ln) -> tuple[bool, bool, bool]:
        return (ln[0] - izquierda > par.alto_linea * SANGRIA_DE_ICONO, ln[2] - izquierda < ancho * RENGLON_CORTO,
                limpia is not None and _dibujo_al_lado(limpia, ln, izquierda + ancho))

    tramos = [(clave, list(grupo)) for clave, grupo in itertools.groupby(par.lineas, key=forma)]
    if not any(clave[2] or (any(clave) and len(grupo) > 1) for clave, grupo in tramos):
        return [caja]
    cajas = []
    for n, ((metido, corto, dibujo), grupo) in enumerate(tramos):
        x0 = max(ln[0] for ln in grupo) if metido and len(grupo) > 1 else caja.x0
        x1 = max(ln[2] for ln in grupo) + 2 if dibujo or (corto and len(grupo) > 1) else caja.x1
        y0 = caja.y0 if n == 0 else grupo[0][1]
        y1 = tramos[n + 1][1][0][1] if n + 1 < len(tramos) else caja.y1
        cajas.append(pymupdf.Rect(x0, y0, x1, y1))
    return cajas


def _html(texto: str, tamano: float, color: tuple[int, int, int], css: str, alineacion: str, negrita: bool = False) -> str:
    import html

    r, g, b = color
    familia = "pylore, serif" if css else "serif"
    peso = "bold" if negrita else "normal"
    return (f"<style>body {{ margin: 0; padding: 0; }} {css}</style><p style=\"font-family: {familia}; "
            f"font-size: {tamano:.2f}px; font-weight: {peso}; text-align: {alineacion}; margin: 0; line-height: 1.15; "
            f"color: rgb({r},{g},{b});\">{html.escape(texto)}</p>")


def rehacer_pagina(pagina: pymupdf.Page, parrafos_: list[Parrafo], traducciones: list[str | None],
                   serif: bool = True) -> pymupdf.Document:
    """Documento de una página: la imagen limpia y los párrafos traducidos en su sitio. Un párrafo sin
    traducción se queda con su texto original (no se borra de la imagen)."""
    # Lo que vuelve igual (nombres propios, un rótulo mal leído) no se borra ni se recompone: el original se ve mejor.
    hechos = [(par, t) for par, t in zip(parrafos_, traducciones, strict=True)
              if t and t.strip().casefold() != par.texto.strip().casefold()]
    limpia = imagen_limpia(pagina, [par for par, _t in hechos])
    nuevo = pymupdf.open()
    destino = nuevo.new_page(width=pagina.rect.width, height=pagina.rect.height)
    destino.insert_image(destino.rect, stream=a_jpg(limpia))
    carpeta, css = layout._fuentes_noto("Serif" if serif else "Sans")
    memoria = io.BytesIO()
    escritor = pymupdf.DocumentWriter(memoria)
    dispositivo = escritor.begin_page(destino.rect)
    altos = [par.alto_linea for par, _t in hechos if len(par.lineas) > 1]
    cuerpo = statistics.median(altos) if altos else 0.0
    for par, texto in hechos:
        # El tamaño de letra sale del alto de las líneas reconocidas (que incluye ascendentes y descendentes);
        # el texto corrido se iguala, que el alto reconocido baila de un párrafo a otro.
        alto = cuerpo if cuerpo and abs(par.alto_linea - cuerpo) < cuerpo * 0.15 else par.alto_linea
        base = max(5.0, alto * 0.82)
        alineacion = "center" if par.centrado else ("justify" if len(par.lineas) > 2 else "left")
        cajas = cajas_de(par, hueco_disponible(par, parrafos_, destino.rect, limpia), limpia)
        color = color_legible(par.color, limpia, pymupdf.Rect(par.caja))

        def html_de(tamano: float, texto=texto, color=color, alineacion=alineacion, negrita=par.negrita) -> str:
            return _html(texto, tamano, color, css, alineacion, negrita)

        t = base
        while t > TAMANO_MINIMO and not layout.cabe(html_de(t), cajas, carpeta):
            t -= 0.25 if t > base * REDUCCION_MAXIMA else 0.5
        historia = layout.crear_historia(html_de(t), carpeta)
        for caja in cajas:
            mas, _ = historia.place(caja)
            historia.draw(dispositivo)
            if not mas:
                break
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
            with rehacer_pagina(orig[p.numero - 1], p.parrafos, textos, p.serif) as nueva:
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
    ruta.write_text(json.dumps([{"numero": p.numero, "serif": p.serif, "parrafos": [vars(x) for x in p.parrafos]} for p in paginas],
                               ensure_ascii=False), encoding="utf-8")


def cargar(ruta: Path) -> list[PaginaEscaneada] | None:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return [PaginaEscaneada(int(d["numero"]), [Parrafo(tuple(x["caja"]), x["texto"], float(x["alto_linea"]),
                                                           [tuple(c) for c in x["lineas"]], bool(x.get("centrado")),
                                                           tuple(x.get("color", (0, 0, 0))), bool(x.get("negrita")))
                                                   for x in d["parrafos"]], bool(d.get("serif", True)))
                for d in datos]
    except (OSError, ValueError, KeyError, TypeError):
        return None
