"""Tablas sin bordes verticales: se traducen por celdas.

BabelDOC no reconoce como tabla la que solo tiene líneas horizontales entre filas, ni la que no tiene
ninguna (muy habitual en los manuales de rol: «Tirada | Resultado»), y funde todas sus celdas en un
párrafo que se sale de la página. PyLore las trata como las capitales decorativas:

1. **Antes de traducir** (`preparar`): las detecta por sus filetes horizontales (al menos tres,
   iguales y apilados) o, si no tienen, por su columna de tiradas («1», «2-11», «38+»…, en orden y
   alineadas, con el resultado en una segunda columna); reconstruye filas y columnas con la posición
   del texto y quita ese texto de la copia que traduce BabelDOC (los filetes se quedan).
2. **Después de cada tramo**: el motor traduce todas las celdas en una sola petición y `restaurar`
   escribe cada una en su celda, con la letra de la página y reduciéndola si no cabe.

Un icono dentro de la frase de una celda («ciertos puntos (✋) del marcador») viaja con ella como en los
párrafos de `iconos`: una marca ⟦n⟧ en su sitio, el icono quitado de la copia y dibujado donde quede la
marca en la traducción.
"""

from __future__ import annotations

import html
import json
import logging
import re
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from . import iconos, layout

log = logging.getLogger(__name__)

MIN_FILETES = 3  # una tabla tiene al menos tres separadores entre filas
TOLERANCIA = 4.0  # puntos de margen al alinear filetes y columnas
REDUCCION_MAXIMA = 0.7  # una celda que no cabe se reduce como mucho al 70 %


@dataclass
class Celda:
    fila: int
    columna: int
    caja: tuple[float, float, float, float]
    original: str  # HTML con <i>/<b>
    tamano: float
    color: int
    elemento: int = 0  # varios elementos en una celda (lista de nombres, «Law» + sus dioses…)
    numero: str = ""  # entrada de un índice: número de página, al que se llega con puntos guía
    fuente: str = ""  # fuente del original («BookAntiqua»): se escribe con ella o con la más parecida
    guia: str = "."  # puntos guía del índice: «.» seguidos o «. » espaciados, como en el original
    iconos: list[iconos.Icono] = field(default_factory=list)  # iconos dentro de la frase (marcas ⟦n⟧ en `original`)
    alineacion: str = "left"  # «center» en el pie de una ilustración: la traducción va centrada bajo ella


@dataclass
class Tabla:
    pagina: int  # 1-based
    caja: tuple[float, float, float, float]
    celdas: list[Celda] = field(default_factory=list)
    tipo: str = "tabla"  # «tabla», «indice» (entradas con puntos guía) o «lista» (líneas cortas)

    @property
    def clave(self) -> str:
        return f"p{self.pagina}-{round(self.caja[0])}-{round(self.caja[1])}"


# --- Detección ---------------------------------------------------------------------------
def _filetes(pagina: pymupdf.Page) -> list[pymupdf.Rect]:
    """Líneas horizontales finas (separadores), de las dibujadas como línea o como rectángulo fino."""
    salida = []
    for d in pagina.get_drawings():
        r = d["rect"]
        if r.height <= 2.5 and r.width >= 40:
            salida.append(r)
    return sorted(salida, key=lambda r: r.y0)


def _grupos_de_filetes(filetes: list[pymupdf.Rect]) -> list[list[pymupdf.Rect]]:
    """Filetes con el mismo inicio y final, apilados: cada grupo es una tabla candidata."""
    grupos: list[list[pymupdf.Rect]] = []
    for r in filetes:
        for g in grupos:
            if abs(g[0].x0 - r.x0) <= TOLERANCIA and abs(g[0].x1 - r.x1) <= TOLERANCIA and r.y0 - g[-1].y0 < 250:
                if r.y0 - g[-1].y0 > 3:  # dos trazos del mismo filete cuentan como uno
                    g.append(r)
                break
        else:
            grupos.append([r])
    grupos = [g for g in grupos if len(g) >= MIN_FILETES]
    # Algunas maquetas parten cada filete por columnas: se unen los grupos contiguos con las mismas alturas.
    unidos: list[list[pymupdf.Rect]] = []
    for g in sorted(grupos, key=lambda g: g[0].x0):
        previo = unidos[-1] if unidos else None
        if (previo and len(previo) == len(g) and abs(max(r.x1 for r in previo) - g[0].x0) <= TOLERANCIA
                and all(abs(a.y0 - b.y0) <= TOLERANCIA for a, b in zip(previo, g, strict=True))):
            unidos[-1] = [pymupdf.Rect(a.x0, a.y0, b.x1, max(a.y1, b.y1)) for a, b in zip(previo, g, strict=True)]
        else:
            unidos.append(g)
    return unidos


def _columnas(lineas: list[dict]) -> list[float]:
    """Inicios de columna: posiciones x donde arrancan líneas en al menos dos filas distintas."""
    inicios: list[list[float]] = []
    for ln in sorted(lineas, key=lambda ln: ln["bbox"][0]):
        x = ln["bbox"][0]
        if inicios and x - inicios[-1][-1] <= TOLERANCIA:
            inicios[-1].append(x)
        else:
            inicios.append([x])
    return [min(g) for g in inicios if len(g) >= 2]


def _partir_por_columnas(ln: dict, columnas: list[float]) -> list[dict]:
    """Una línea del PDF puede juntar texto de dos columnas («Knight  * Summons…»): se parte en un
    trozo por columna según dónde empieza cada fragmento."""
    def columna(x: float) -> int:
        return max((i for i, c in enumerate(columnas) if c <= x + TOLERANCIA), default=0)

    trozos: dict[int, list[dict]] = {}
    for sp in ln["spans"]:
        if sp["text"].strip():
            trozos.setdefault(columna(sp["bbox"][0]), []).append(sp)
    if len(trozos) <= 1:
        return [ln]
    salida = []
    for spans in trozos.values():
        caja = pymupdf.Rect(spans[0]["bbox"])
        for sp in spans[1:]:
            caja |= pymupdf.Rect(sp["bbox"])
        salida.append({**ln, "bbox": tuple(caja), "spans": spans})
    return salida


def _texto(ln: dict) -> str:
    return "".join(sp["text"] for sp in ln["spans"]).strip()


def _continua(previa: dict, ln: dict, derecha: float, ancho: float, parrafo: bool) -> bool:
    """¿`ln` sigue el texto de `previa` (misma frase partida) o empieza un elemento nuevo de la celda?"""
    antes, ahora = _texto(previa), _texto(ln)
    if not antes or not ahora:
        return True
    alto = previa["bbox"][3] - previa["bbox"][1]
    if abs(ln["bbox"][1] - previa["bbox"][1]) < alto * 0.3:
        return True  # misma altura: trozos de una misma línea visual («Range: …  Duration: …  Save: …»)
    # Las líneas seguidas de un párrafo se tocan o se solapan; un hueco de unos puntos ya separa
    # elementos (la cita y el párrafo de «General», «Manifestation» y «Corruption» en la misma fila).
    if ln["bbox"][1] - previa["bbox"][3] > max(2.5, alto * 0.2):
        return False
    if antes.endswith(("-", "\u00ad", ",", ";", "(", "/", "\u2014", "\u2013", "&")) or ahora[0].islower():
        return True
    if ahora[0] in "([\"\u201c\u00ab" or not ahora[0].isalpha() and not antes.endswith((".", ":", "!", "?")):
        return True
    if parrafo:
        return True  # una celda con forma de párrafo solo se parte por un hueco vertical
    ultima_palabra = antes.split()[-1]
    if ultima_palabra.isalpha() and ultima_palabra.islower() and len(ultima_palabra) <= 3:
        return True  # «Ball of» / «Yarn»: una línea no acaba en «of», «the», «and»…
    # En una lista, cada línea en mayúscula es otro elemento.
    return False


def _llena(ln: dict, derecha: float, ancho: float) -> bool:
    # Un tabulador al final ensancha la caja de la línea hasta el borde: no cuenta como texto.
    if "".join(sp["text"] for sp in ln["spans"]).rstrip(" ").endswith("\t"):
        return False
    return ln["bbox"][2] >= derecha - max(12.0, ancho * 0.15)


def _elementos(lns: list[dict], derecha: float, ancho: float) -> list[list[dict]]:
    """Parte las líneas de una celda en elementos (cada uno se traduce y se coloca por separado)."""
    salida: list[list[dict]] = []
    lns = sorted(lns, key=lambda ln: (ln["bbox"][1], ln["bbox"][0]))
    parrafo = len(lns) >= 2 and sum(_llena(ln, derecha, ancho) for ln in lns[:-1]) >= (len(lns) - 1) * 0.6
    for ln in lns:
        if salida and _continua(salida[-1][-1], ln, derecha, ancho, parrafo):
            salida[-1].append(ln)
        else:
            salida.append([ln])
    return salida


# Comienzo típico de un elemento de lista: cifra («1 x Leader»), guion o viñeta, o una etiqueta con dos
# puntos («Publisher: …»).
_RE_ELEMENTO = re.compile(r"^(?:\d|[-\u2013\u2014\u2022\u25aa\u25cf*·]\s|[^\W\d_][\w'’ ]{0,24}:\s)")


def _negrita(ln: dict) -> bool:
    spans = [sp for sp in ln["spans"] if sp["text"].strip()]
    return bool(spans) and all(sp["flags"] & 16 or "bold" in sp["font"].lower() for sp in spans)


def _elementos_de_lista(lns: list[dict]) -> list[list[dict]]:
    """Elementos de una lista: cada línea, salvo las que siguen la anterior (minúscula, coma, guion, o
    una línea anterior que llega al borde sin acabar la frase: un párrafo partido en varias líneas).
    Un título en negrita es siempre un elemento propio."""
    salida: list[list[dict]] = []
    borde = max((ln["bbox"][2] for ln in lns), default=0)
    ancho = borde - min((ln["bbox"][0] for ln in lns), default=0)
    for ln in sorted(lns, key=lambda ln: ln["bbox"][1]):
        previa = salida[-1][-1] if salida else None
        antes = _texto(previa) if previa else ""
        ahora = _texto(ln)
        ultima = antes.split()[-1] if antes.split() else ""
        sigue = bool(salida) and not _negrita(previa) and not (_negrita(ln) and not ahora[:1].islower()) and not _RE_ELEMENTO.match(ahora) and (
            ahora[:1].islower() or antes.endswith((",", ";", "-", "(", "&", "\u2014", "\u2013"))
            or (ultima.isalpha() and ultima.islower() and len(ultima) <= 3)
            or (antes[-1:].isalpha() and _llena(previa, borde, ancho)))  # llega al borde a media frase
        if sigue:
            salida[-1].append(ln)
        else:
            salida.append([ln])
    return salida


def _marco(pagina: pymupdf.Page, x0: float, x1: float, y_ultimo: float) -> float | None:
    """Fondo del recuadro que encierra la tabla (si lo hay): el último grupo de filas llega hasta él."""
    fondos = []
    for d in pagina.get_drawings():
        r = d["rect"]
        if r.x0 <= x0 + TOLERANCIA and r.x1 >= x1 - TOLERANCIA and r.y0 < y_ultimo and r.y1 > y_ultimo + 6 and r.height > 20:
            fondos.append(r.y1)
    return min(fondos) if fondos else None


# Clave de una tabla de tirada: «1», «2-11», «12–13», «38+».
_RE_CLAVE = re.compile(r"^\d{1,3}(?:\s*[-\u2013\u2014]\s*\d{1,3})?\+?$")


def _fragmentos(lineas: list[dict]) -> list[dict]:
    """Cada línea partida por sus huecos horizontales (un tabulador o más de 6 puntos): «Roll d14» y
    «Dragon is…» en la misma línea del PDF son dos fragmentos, uno por columna."""
    salida = []
    for ln in lineas:
        grupos: list[list[dict]] = []
        fin: float | None = None  # borde derecho del texto anterior (infinito tras un tabulador)
        for sp in ln["spans"]:
            if not sp["text"].strip():
                if "\t" in sp["text"]:
                    fin = float("inf")
                continue
            if not grupos or fin is None or sp["bbox"][0] - fin > 6:
                grupos.append([])
            grupos[-1].append(sp)
            fin = float("inf") if sp["text"].rstrip(" ").endswith("\t") else sp["bbox"][2]
        for spans in grupos:
            caja = pymupdf.Rect(spans[0]["bbox"])
            for sp in spans[1:]:
                caja |= pymupdf.Rect(sp["bbox"])
            salida.append({**ln, "bbox": tuple(caja), "spans": spans})
    return salida


def _numero_clave(texto: str) -> int:
    return int(re.match(r"\d+", texto).group())


def _insignias(pagina: pymupdf.Page) -> list[pymupdf.Rect]:
    """Formas rellenas pequeñas (círculos, placas) donde suele ir el número de una llamada."""
    salida = []
    for d in pagina.get_drawings():
        r = pymupdf.Rect(d["rect"])
        if d.get("fill") is not None and 4 <= r.width <= 40 and 4 <= r.height <= 40 and r.width <= r.height * 2.5:
            salida.append(r)
    return salida


def _en_insignia(caja: tuple, insignias: list[pymupdf.Rect]) -> bool:
    """¿Está el texto dentro de una insignia de su tamaño (no de un fondo grande)?"""
    texto = pymupdf.Rect(caja)
    centro = pymupdf.Point((texto.x0 + texto.x1) / 2, (texto.y0 + texto.y1) / 2)
    return any(centro in r and r.height <= max(texto.height, 1) * 3.5 for r in insignias)


def detectar_sin_filetes(pagina: pymupdf.Page, ocupadas: list[pymupdf.Rect]) -> list[dict]:
    """Tablas de tirada sin filetes: una columna de claves («1-3», «4-6», «38+»…) en orden creciente y
    alineadas, cada una con su resultado a la derecha (que puede seguir en varias líneas alineadas con
    él). Opcionalmente, una cabecera justo encima con un texto en cada columna («Roll d14 | Dragon is…»)."""
    frs = [f for f in _fragmentos(layout.lineas(pagina))
           if not any(pymupdf.Rect(f["bbox"]).intersects(o) for o in ocupadas)]
    if not frs:
        return []
    alto = statistics.median(f["bbox"][3] - f["bbox"][1] for f in frs)

    def a_la_derecha(k: dict) -> dict | None:
        candidatos = [f for f in frs if f is not k and abs(f["bbox"][1] - k["bbox"][1]) <= alto * 0.3
                      and f["bbox"][0] >= k["bbox"][2] - 1]
        return min(candidatos, key=lambda f: f["bbox"][0]) if candidatos else None

    # Un número dentro de un círculo o una placa dibujada es una llamada de una leyenda («① Rasgo de
    # nivel: …»), no la clave de una tabla de tirada: esas líneas son párrafos y BabelDOC los coloca bien.
    insignias = _insignias(pagina)
    claves = [f for f in frs if _RE_CLAVE.match(_texto(f)) and f["bbox"][2] - f["bbox"][0] < 45
              and not _en_insignia(f["bbox"], insignias)]
    grupos: list[list[dict]] = []
    for k in sorted(claves, key=lambda f: f["bbox"][0]):
        if grupos and abs(grupos[-1][0]["bbox"][0] - k["bbox"][0]) <= TOLERANCIA:
            grupos[-1].append(k)
        else:
            grupos.append([k])

    encontradas = []
    for grupo in grupos:
        x_clave = statistics.median(k["bbox"][0] for k in grupo)
        filas = [(k, a_la_derecha(k)) for k in sorted(grupo, key=lambda f: f["bbox"][1])]
        filas = [(k, d) for k, d in filas if d is not None]
        if len(filas) < 3:
            continue
        x_texto = statistics.median(d["bbox"][0] for _, d in filas)
        filas = [(k, d) for k, d in filas if abs(d["bbox"][0] - x_texto) <= TOLERANCIA]

        def en_franja(f: dict, x_texto: float = x_texto, x_clave: float = x_clave) -> bool:
            return x_clave - TOLERANCIA <= f["bbox"][0] <= x_texto + TOLERANCIA

        # Rachas de filas seguidas: entre dos claves solo puede haber continuaciones del resultado.
        rachas: list[list[tuple[dict, dict]]] = []
        for k, d in filas:
            previa = rachas[-1][-1] if rachas else None
            if previa is not None:
                entre = [f for f in frs if en_franja(f) and previa[0]["bbox"][1] + 1 < f["bbox"][1] < k["bbox"][1] - 1]
                seguidas = all(abs(f["bbox"][0] - x_texto) <= TOLERANCIA for f in entre)
                cerca = k["bbox"][1] - max([previa[1]["bbox"][3], *(f["bbox"][3] for f in entre)]) <= alto * 3
                creciente = _numero_clave(_texto(k)) > _numero_clave(_texto(previa[0]))
                if seguidas and cerca and creciente:
                    rachas[-1].append((k, d))
                    continue
            rachas.append([(k, d)])

        for racha in rachas:
            if len(racha) < 3:
                continue
            # Continuaciones del último resultado: líneas seguidas alineadas con la columna de texto.
            fondo = racha[-1][1]["bbox"][3]
            ultima_y = racha[-1][0]["bbox"][1]
            for f in sorted((f for f in frs if f["bbox"][1] > ultima_y + 1), key=lambda f: f["bbox"][1]):
                if not en_franja(f):
                    continue
                if abs(f["bbox"][0] - x_texto) > TOLERANCIA or f["bbox"][1] - fondo > alto * 0.9:
                    break
                fondo = max(fondo, f["bbox"][3])
            # Cabecera: un texto en cada columna, justo encima de la primera fila.
            primera = racha[0][0]["bbox"][1]
            cabecera = [f for f in frs if en_franja(f) or abs(f["bbox"][0] - x_texto) <= TOLERANCIA]
            cabecera = [f for f in cabecera if primera - alto * 3.5 <= f["bbox"][1] < primera - 1]
            izquierda = [f for f in cabecera if abs(f["bbox"][0] - x_clave) <= TOLERANCIA]
            derecha = [f for f in cabecera if abs(f["bbox"][0] - x_texto) <= TOLERANCIA]
            filas_y = [k["bbox"][1] - 1 for k, _ in racha]
            if izquierda and derecha and abs(izquierda[-1]["bbox"][1] - derecha[-1]["bbox"][1]) <= alto * 0.3:
                arriba = min(izquierda[-1]["bbox"][1], derecha[-1]["bbox"][1]) - 1
                filas_y = [arriba, *filas_y]
            # La última fila puede crecer hasta lo siguiente que haya debajo (la traducción suele ser
            # más larga y, sin ese hueco, habría que reducir la letra de toda la tabla).
            borde = max(f["bbox"][2] for f in frs if (en_franja(f) or abs(f["bbox"][0] - x_texto) <= TOLERANCIA)
                        and filas_y[0] <= f["bbox"][1] < fondo)
            debajo = [f["bbox"][1] for f in frs if f["bbox"][1] > fondo + 1 and f["bbox"][0] < borde and f["bbox"][2] > x_clave]
            libre = min([*debajo, pagina.rect.height - alto * 3]) - 2
            limites = [*filas_y, max(fondo + 1, min(libre, fondo + alto * 4))]
            arriba = limites[0]
            todas = [f for f in frs if (en_franja(f) or abs(f["bbox"][0] - x_texto) <= TOLERANCIA)
                     and arriba <= f["bbox"][1] < fondo]
            fondo = limites[-1]
            borde_derecho = max(f["bbox"][2] for f in todas)
            columnas = [x_clave, x_texto]
            celdas: dict[tuple[int, int], list[dict]] = {}
            for f in todas:
                centro = (f["bbox"][1] + f["bbox"][3]) / 2
                fila = next((i for i in range(len(limites) - 1) if limites[i] <= centro <= limites[i + 1]), None)
                col = 1 if f["bbox"][0] >= x_texto - TOLERANCIA else 0
                if fila is not None:
                    celdas.setdefault((fila, col), []).append(f)
            encontradas.append({"caja": (x_clave - 2, arriba, borde_derecho, fondo), "limites": limites,
                                "columnas": columnas, "borde_derecho": borde_derecho, "celdas": celdas, "lineas": todas})
    return encontradas


MIN_FILAS_CUADRICULA = 4  # una cuadrícula sin filetes tiene al menos cuatro filas seguidas
MAX_CARACTERES_CELDA = 32  # una celda de tabla es corta: más largas, son columnas de texto corrido


def detectar_cuadricula(pagina: pymupdf.Page, ocupadas: list[pymupdf.Rect]) -> list[dict]:
    """Tablas sin filetes: filas de un renglón con el mismo reparto de columnas («Vino | +1 | 2 s.s.»,
    cabecera incluida), cada celda alineada a la izquierda con las de arriba. Sin esto cada columna
    parecía una lista aparte y BabelDOC fundía la primera en un solo párrafo."""
    frs = [f for f in _fragmentos(layout.lineas(pagina))
           if not any(pymupdf.Rect(f["bbox"]).intersects(o) for o in ocupadas) and abs(f["dir"][1]) < 0.01]
    if len(frs) < MIN_FILAS_CUADRICULA * 2:
        return []
    alto = statistics.median(f["bbox"][3] - f["bbox"][1] for f in frs)
    filas: list[list[dict]] = []
    for f in sorted(frs, key=lambda f: (f["bbox"][1], f["bbox"][0])):
        if filas and abs(filas[-1][0]["bbox"][1] - f["bbox"][1]) <= alto * 0.3:
            filas[-1].append(f)
        else:
            filas.append([f])
    derecha_pagina = min(max(f["bbox"][2] for f in frs), pagina.rect.width - 30)

    def encaja(fila: list[dict], columnas: list[float]) -> bool:
        xs = [f["bbox"][0] for f in fila]
        return (len(fila) >= 2 and all(any(abs(x - c) <= TOLERANCIA for c in columnas) for x in xs)
                and len({round(x / (TOLERANCIA * 2)) for x in xs}) == len(xs))

    encontradas = []
    i = 0
    while i < len(filas):
        if not 2 <= len(filas[i]) <= 6:
            i += 1
            continue
        columnas = [f["bbox"][0] for f in sorted(filas[i], key=lambda f: f["bbox"][0])]
        racha = [filas[i]]
        for fila in filas[i + 1:]:
            paso = fila[0]["bbox"][1] - racha[-1][0]["bbox"][1]
            if not encaja(fila, columnas) or not alto * 0.8 <= paso <= alto * 3:
                break
            racha.append(fila)
        if len(racha) >= 3:
            # Un renglón mucho más pegado al anterior que el resto sigue la misma celda («Number of Coins» /
            # «Equal to 1 GP» en una cabecera de dos líneas): se une a la fila de arriba.
            pasos = [b[0]["bbox"][1] - a[0]["bbox"][1] for a, b in zip(racha, racha[1:], strict=False)]
            normal = statistics.median(pasos)
            unidas = [racha[0]]
            for fila, paso in zip(racha[1:], pasos, strict=True):
                if paso < normal * 0.75 and paso <= alto * 1.15:
                    unidas[-1] = [*unidas[-1], *fila]
                else:
                    unidas.append(fila)
            racha = unidas
        dentro = [f for fila in racha for f in fila]
        usadas = sum(1 for c in columnas if any(abs(f["bbox"][0] - c) <= TOLERANCIA for f in dentro))
        if (len(racha) < MIN_FILAS_CUADRICULA or usadas < 2
                or statistics.median(len(_texto(f)) for f in dentro) > MAX_CARACTERES_CELDA):
            i += 1  # otra fila de partida puede dar una racha mejor
            continue
        i += len(racha)
        arriba = racha[0][0]["bbox"][1] - 1
        debajo = [f["bbox"][1] for f in frs if f["bbox"][1] > racha[-1][0]["bbox"][3] + 1 and f["bbox"][2] > columnas[0]
                  and f["bbox"][0] < max(f["bbox"][2] for f in dentro)]
        fondo = racha[-1][0]["bbox"][3]
        limites = [arriba]
        for previa, siguiente in zip(racha, racha[1:], strict=False):
            limites.append((max(f["bbox"][3] for f in previa) + min(f["bbox"][1] for f in siguiente)) / 2)
        limites.append(max(fondo + 1, min([*debajo, fondo + alto * 2.5]) - 2))
        celdas: dict[tuple[int, int], list[dict]] = {}
        for fila, grupo in enumerate(racha):
            for f in grupo:
                col = min(range(len(columnas)), key=lambda c: abs(columnas[c] - f["bbox"][0]))
                celdas.setdefault((fila, col), []).append(f)
        borde = max(max(f["bbox"][2] for f in dentro), derecha_pagina if derecha_pagina > columnas[-1] + alto * 3 else 0)
        encontradas.append({"caja": (columnas[0] - 2, arriba, borde, limites[-1]), "limites": limites, "columnas": columnas,
                            "borde_derecho": borde, "celdas": celdas, "lineas": dentro})
    return encontradas


# Entrada de índice: «Chapter One: An Overview of Nehwon.......... 3».
# Entrada de índice: título, puntos guía y el número de página o un intervalo («… 17», «… 18-19»).
_RE_INDICE = re.compile(r"^(.*?[^.\s])\s*(?:\.\s*){4,}(\d{1,4}(?:\s*[-\u2013]\s*\d{1,4})?)\s*$")


def _recortar(f: dict, largo: int) -> dict:
    """El fragmento con solo sus primeros `largo` caracteres (sin puntos guía ni número)."""
    spans, resto = [], largo
    for sp in f["spans"]:
        if resto <= 0:
            break
        trozo = sp["text"][:resto]
        resto -= len(sp["text"])
        spans.append({**sp, "text": trozo})
    return {**f, "spans": spans}


def detectar_indice(pagina: pymupdf.Page, ocupadas: list[pymupdf.Rect]) -> list[dict]:
    """Índices con puntos guía: al menos tres entradas seguidas con el borde derecho alineado. Cada
    entrada es una fila (el título se traduce; los puntos y el número se vuelven a poner)."""
    frs = [f for f in _fragmentos(layout.lineas(pagina)) if not any(pymupdf.Rect(f["bbox"]).intersects(o) for o in ocupadas)]
    # De arriba abajo: cada entrada se une al grupo con el mismo borde derecho cuya última entrada está
    # justo encima. (Ordenar por el borde derecho partía el índice cuando los números no acaban
    # exactamente en el mismo punto: «…4», «…11», «…102».)
    entradas = sorted((f for f in frs if _RE_INDICE.match(_texto(f))), key=lambda f: f["bbox"][1])
    grupos: list[list[dict]] = []
    for f in entradas:
        grupo = next((g for g in reversed(grupos) if abs(g[-1]["bbox"][2] - f["bbox"][2]) <= TOLERANCIA
                      and -2 < f["bbox"][1] - g[-1]["bbox"][3] < 40), None)
        if grupo is None:
            grupos.append([f])
        else:
            grupo.append(f)
    salida = []
    for g in grupos:
        if len(g) < 3:
            continue
        g.sort(key=lambda f: f["bbox"][1])
        alto = statistics.median(f["bbox"][3] - f["bbox"][1] for f in g)
        derecha = max(f["bbox"][2] for f in g)
        # Los apartados sin número entre las entradas («Solo Play», «Component Overview») son del índice:
        # sueltos, BabelDOC los escribía con otra letra, diminutos y encima de la entrada siguiente.
        izquierda = min(f["bbox"][0] for f in g)
        apartados = [f for f in frs if not any(f is e for e in g) and not _RE_INDICE.match(_texto(f))
                     and g[0]["bbox"][1] < (f["bbox"][1] + f["bbox"][3]) / 2 < g[-1]["bbox"][3]
                     and f["bbox"][0] >= izquierda - TOLERANCIA and f["bbox"][2] <= derecha and len(_texto(f)) <= 60
                     and not any(e["bbox"][1] < f["bbox"][3] - 1 and e["bbox"][3] > f["bbox"][1] + 1 for e in g)]
        g = sorted(g + apartados, key=lambda f: f["bbox"][1])
        limites = [f["bbox"][1] - 1 for f in g] + [g[-1]["bbox"][3] + alto * 0.5]
        celdas, numeros, guias = {}, {}, {}
        for i, f in enumerate(g):
            m = _RE_INDICE.match(_texto(f))
            if m is None:  # un apartado: solo su título
                celdas[(i, 0)] = [f]
                continue
            titulo = m.group(1)
            celdas[(i, 0)] = [_recortar(f, len(_texto(f)) - len(_texto(f).lstrip()) + len(titulo))]
            numeros[i] = m.group(2)
            guias[i] = ". " if re.search(r"\. \.", _texto(f)) else "."
        x0 = min(f["bbox"][0] for f in g)
        salida.append({"caja": (x0, limites[0], derecha, limites[-1]), "limites": limites, "columnas": [x0],
                       "borde_derecho": derecha, "celdas": celdas, "lineas": g, "numeros": numeros, "guias": guias,
                       "sangrias": {i: f["bbox"][0] for i, f in enumerate(g)}})
    return salida


_RE_LLAMADA = re.compile(r"\d{1,3}|[A-Z]")


def llamada_inicial(ln: dict, insignias: list[pymupdf.Rect]) -> dict | None:
    """El fragmento con el número de una llamada en un círculo con que empieza la línea («①», «13 Supply
    Area»: con dos cifras, número y título van en una misma línea), o None."""
    spans = [sp for sp in ln["spans"] if sp["text"].strip()]
    if spans and _RE_LLAMADA.fullmatch(spans[0]["text"].strip()) and _en_insignia(spans[0]["bbox"], insignias):
        return spans[0]
    return None


def _sin_llamada(ln: dict, insignias: list[pymupdf.Rect]) -> dict:
    """La línea sin el número en círculo del principio: el título se alinea con su descripción y el número
    se deja como en el original (figures)."""
    llamada = llamada_inicial(ln, insignias)
    resto = [sp for sp in ln["spans"] if sp is not llamada] if llamada is not None else []
    if not any(sp["text"].strip() for sp in resto):
        return ln
    while not resto[0]["text"].strip():
        resto.pop(0)
    caja = pymupdf.Rect(resto[0]["bbox"])
    for sp in resto[1:]:
        caja |= pymupdf.Rect(sp["bbox"])
    return {**ln, "spans": resto, "bbox": tuple(caja)}


def _elemento_de_leyenda(racha: list[dict], insignias: list[pymupdf.Rect]) -> bool:
    """«① Discard Area / Here the player will place…»: un título corto en negrita con un número en círculo
    a su izquierda y su descripción debajo. BabelDOC junta título y descripción en un párrafo
    («Área de descarteAquí el jugador…»); como lista, el título va en su línea."""
    if len(racha) < 2 or not _negrita(racha[0]) or any(_negrita(r) for r in racha[1:]) or len(_texto(racha[0]).split()) > 8:
        return False
    titulo = pymupdf.Rect(racha[0]["bbox"])
    return any(r.x1 <= titulo.x0 + 1 and r.x1 >= titulo.x0 - 20 and r.y0 < titulo.y1 and r.y1 > titulo.y0 for r in insignias)


def _forma_de_lista(racha: list[dict]) -> bool:
    """Las líneas de una lista son de un mismo tamaño, salvo un título más grande al principio («Defense
    Token / Used on an Enemy…»): encabezados de 12 pt entre párrafos de 8 pt son texto corrido. Y la
    primera no sigue la frase de la línea de encima («…speed up the game do the / following per level…»)."""
    if not racha or _texto(racha[0])[:1].islower():
        return False
    tamanos = [layout.tamano_dominante(r["spans"]) for r in racha]
    minimo = min(tamanos)
    i = 0
    while i < len(tamanos) and tamanos[i] > minimo * 1.15:
        i += 1
    return all(t <= minimo * 1.15 for t in tamanos[i:])


def detectar_listas(pagina: pymupdf.Page, ocupadas: list[pymupdf.Rect]) -> list[dict]:
    """Listas de líneas cortas (bibliografías, créditos, enumeraciones sin viñeta): BabelDOC las junta
    en un párrafo corrido. Hacen falta al menos cuatro líneas seguidas, alineadas a la izquierda y que
    en su mayoría no llegan al borde derecho de su columna; cada elemento se traduce por separado."""
    insignias = _insignias(pagina)
    lineas = [_sin_llamada(ln, insignias) for ln in layout.lineas(pagina) if _texto(ln)
              and not any(pymupdf.Rect(ln["bbox"]).intersects(o) for o in ocupadas)]
    if len(lineas) < 4:
        return []
    salida = []
    usadas: set[int] = set()
    por_x = sorted(lineas, key=lambda ln: (round(ln["bbox"][0] / TOLERANCIA), ln["bbox"][1]))
    for inicio in por_x:
        if id(inicio) in usadas:
            continue
        x = inicio["bbox"][0]
        # Columna: líneas que empiezan en la misma x, y su borde derecho habitual (el de los párrafos).
        columna = sorted((ln for ln in lineas if abs(ln["bbox"][0] - x) <= TOLERANCIA), key=lambda ln: ln["bbox"][1])
        if len(columna) < 2:
            continue
        borde = max(ln["bbox"][2] for ln in columna)
        ancho = borde - x
        if ancho < 60 and not insignias:
            continue
        alto = statistics.median(ln["bbox"][3] - ln["bbox"][1] for ln in columna)
        racha: list[dict] = []
        for ln in columna + [None]:
            seguida = ln is not None and racha and ln["bbox"][1] - racha[-1]["bbox"][3] <= alto * 1.2
            # El salto de un título en negrita a su descripción no marca el interlineado («Defense Track / …»).
            # Tras título y primera línea, otra en negrita es ya el título siguiente.
            titulo_y_texto = len(racha) == 2 and _negrita(racha[0]) and not _negrita(racha[1])
            if seguida and titulo_y_texto and _negrita(ln):
                seguida = False
            if seguida and len(racha) >= 2 and not titulo_y_texto:
                # Mismo interlineado: un párrafo (12 pt) seguido de una lista (18 pt) son dos cosas.
                paso, nuevo = racha[-1]["bbox"][1] - racha[-2]["bbox"][1], ln["bbox"][1] - racha[-1]["bbox"][1]
                seguida = abs(nuevo - paso) <= paso * 0.25
            if ln is not None and (not racha or seguida):
                racha.append(ln)
                continue
            if (ln is not None and len(racha) == 2 and not titulo_y_texto and ln["bbox"][1] - racha[-1]["bbox"][3] <= alto * 1.2
                    and not _elemento_de_leyenda(racha, insignias)):
                # Otro interlineado entre la primera y la segunda: la primera es un título («70 Tokens (see
                # page 21…):») y la lista empieza en la segunda. El título se queda para BabelDOC.
                racha = [racha[-1], ln]
                continue
            cortas = [r for r in racha if r["bbox"][2] < borde - ancho * 0.25]
            # Un párrafo de líneas cortas (columna estrecha, texto sin justificar) no es una lista: sus
            # líneas siguen la frase de la anterior y muchas empiezan en minúscula.
            siguen = sum(_texto(r)[:1].islower() for r in racha[1:])
            lista = (len(racha) >= 4 and len(cortas) >= len(racha) * 0.75 and not any(_texto(r).endswith("-") for r in racha)
                     and siguen < max(2, (len(racha) - 1) * 0.3) and ancho >= 60 and _forma_de_lista(racha))
            leyenda = _elemento_de_leyenda(racha, insignias)
            if (lista or leyenda) and not any(id(r) in usadas for r in racha):
                usadas.update(id(r) for r in racha)
                limites = [r["bbox"][1] - 1 for r in racha] + [racha[-1]["bbox"][3] + 1]
                celdas = {(0, 0): racha}
                salida.append({"caja": (x, limites[0], borde, limites[-1]), "limites": [limites[0], limites[-1]],
                               "columnas": [x], "borde_derecho": borde, "celdas": celdas, "lineas": racha, "lista": True,
                               "leyenda": leyenda})
            racha = [ln] if ln is not None else []
    return salida


def detectar_rotulos(pagina: pymupdf.Page, ocupadas: list[pymupdf.Rect]) -> list[dict]:
    """Títulos cortos uno al lado del otro en la misma línea, cada uno en su cinta («Co-op | Areas of
    play»). BabelDOC los junta en un párrafo que cruza las dos cintas; como una fila de tabla, cada uno se
    traduce y se coloca en su sitio."""
    bloques = pagina.get_text("dict")["blocks"]
    sueltas = []  # líneas que son un bloque entero (un rótulo, no parte de un párrafo)
    tamanos = []
    for b in bloques:
        lns = [ln for ln in b.get("lines", []) if _texto(ln) and abs(ln["dir"][1]) <= 0.01]
        for ln in lns:
            tamanos += [sp["size"] for sp in ln["spans"] if sp["text"].strip()] * len(_texto(ln))
        if len(lns) == 1 and not any(pymupdf.Rect(lns[0]["bbox"]).intersects(o) for o in ocupadas):
            sueltas.append(lns[0])
    lineas = [ln for b in bloques for ln in b.get("lines", []) if _texto(ln)]
    if len(sueltas) < 2 or not tamanos:
        return _pies_de_ilustracion(pagina, lineas, ocupadas)
    cuerpo = statistics.median(tamanos)
    # Con palabras (no números de un mapa ni llamadas) y más grandes que el texto corrido.
    titulos = [ln for ln in sueltas if len(_texto(ln).split()) <= 4 and sum(c.isalpha() for c in _texto(ln)) >= 3
               and layout.tamano_dominante(ln["spans"]) >= cuerpo * 1.2]
    salida = []
    usadas: set[int] = set()
    for ln in sorted(titulos, key=lambda ln: ln["bbox"][0]):
        if id(ln) in usadas:
            continue
        fila = [ln]
        tamano = layout.tamano_dominante(ln["spans"])
        for otra in sorted(titulos, key=lambda o: o["bbox"][0]):
            previa = fila[-1]
            if (id(otra) not in usadas and otra["bbox"][0] > previa["bbox"][2] and abs(otra["bbox"][3] - previa["bbox"][3]) < 1.5
                    and abs(layout.tamano_dominante(otra["spans"]) - tamano) < 0.6
                    and tamano <= otra["bbox"][0] - previa["bbox"][2] <= tamano * 6):
                fila.append(otra)
        usadas.update(id(x) for x in fila)
        if len(fila) != 2:  # una cinta y su compañera; más rótulos en fila son una ilustración (REMOVE | SKILLS | …)
            continue
        y0, y1 = min(x["bbox"][1] for x in fila) - 1, max(x["bbox"][3] for x in fila) + 1
        borde = fila[-1]["bbox"][2] + tamano * 2  # el último puede alargarse un poco por su cinta
        salida.append({"caja": (fila[0]["bbox"][0], y0, borde, y1), "limites": [y0, y1], "columnas": [x["bbox"][0] for x in fila],
                       "borde_derecho": borde, "celdas": {(0, i): [x] for i, x in enumerate(fila)}, "lineas": fila})
    return salida + _pies_de_ilustracion(pagina, lineas, ocupadas + [pymupdf.Rect(h["caja"]) for h in salida])


def _figuras(pagina: pymupdf.Page) -> list[pymupdf.Rect]:
    """Ilustraciones de la página (imágenes y dibujos), sin los fondos que la cubren casi entera."""
    ancho = pagina.rect.width * 0.6
    cajas = [pymupdf.Rect(i["bbox"]) for i in pagina.get_image_info()] + [d["rect"] for d in pagina.get_drawings()]
    return [r for r in cajas if 20 <= r.width <= ancho and r.height >= 20]


def _ilustracion_encima(ln: dict, figuras: list[pymupdf.Rect]) -> pymupdf.Rect | None:
    """La ilustración justo encima de una línea y centrada con ella, si la línea es su pie."""
    caja = pymupdf.Rect(ln["bbox"])
    centro = (caja.x0 + caja.x1) / 2
    candidatas = [f for f in figuras if caja.y0 - caja.height * 3 <= f.y1 <= caja.y0 + 2 and f.x0 < centro < f.x1
                  and abs((f.x0 + f.x1) / 2 - centro) <= max(caja.height, f.width * 0.15)]
    return max(candidatas, key=lambda f: f.y1, default=None)


def _pies_de_ilustracion(pagina: pymupdf.Page, lineas: list[dict], ocupadas: list[pymupdf.Rect]) -> list[dict]:
    """Pies de ilustraciones puestas una al lado de la otra («1 Map Board (double sided)» bajo un tablero y
    «3 Player Boards…» bajo el siguiente; «Watch How to Play Video» bajo un QR…). BabelDOC junta los pies de
    la misma línea en un párrafo que cruza las ilustraciones: cada uno se traduce aparte y se escribe
    centrado bajo la suya, con el ancho de la ilustración (sin llegar al pie de al lado)."""
    figuras = _figuras(pagina)
    pies = []
    for ln in lineas:
        texto = _texto(ln)
        caja = pymupdf.Rect(ln["bbox"])
        # Un pie de una sola línea: sin otra línea de texto pegada encima o debajo (eso es un párrafo).
        pegada = any(o is not ln and o["bbox"][0] < caja.x1 and o["bbox"][2] > caja.x0
                     and (abs(o["bbox"][1] - caja.y1) < caja.height * 0.6 or abs(caja.y0 - o["bbox"][3]) < caja.height * 0.6)
                     for o in lineas)
        if (sum(c.isalpha() for c in texto) >= 3 and abs(ln["dir"][1]) <= 0.01 and not pegada
                and not any(caja.intersects(o) for o in ocupadas)):
            figura = _ilustracion_encima(ln, figuras)
            if figura is not None:
                pies.append((ln, figura))
    salida = []
    usados: set[int] = set()
    recuadros: list[pymupdf.Rect] | None = None
    for ln, figura in sorted(pies, key=lambda x: x[0]["bbox"][0]):
        if id(ln) in usados:
            continue
        tamano = layout.tamano_dominante(ln["spans"])
        fila = [(ln, figura)]
        for otra, f in sorted(pies, key=lambda x: x[0]["bbox"][0]):
            previa = fila[-1][0]
            if (id(otra) not in usados and otra is not previa and otra["bbox"][0] >= previa["bbox"][2] + tamano
                    and abs(otra["bbox"][3] - previa["bbox"][3]) < 1.5 and abs(layout.tamano_dominante(otra["spans"]) - tamano) < 0.6
                    and f != fila[-1][1]):
                fila.append((otra, f))
        if len(fila) < 2:
            continue
        usados.update(id(x) for x, _f in fila)
        lineas = [x for x, _f in fila]
        propias = {id(x) for x in lineas}
        otras = [pymupdf.Rect(o["bbox"]) for o in layout.lineas(pagina) if id(o) not in propias and _texto(o)]
        if recuadros is None:
            recuadros = [d["rect"] for d in pagina.get_drawings() if d["rect"].height < pagina.rect.height * 0.6]
        cajas = {}
        for i, (x, f) in enumerate(fila):
            caja = pymupdf.Rect(x["bbox"])
            centro = (caja.x0 + caja.x1) / 2
            izquierda = (lineas[i - 1]["bbox"][2] + caja.x0) / 2 if i else 0.0
            derecha = (caja.x1 + lineas[i + 1]["bbox"][0]) / 2 if i + 1 < len(lineas) else pagina.rect.width
            mitad = min(max(f.width / 2, caja.width / 2 + 2), centro - izquierda, derecha - centro)
            # Puede bajar una línea más (la traducción suele ser más larga) si debajo no hay otro texto.
            abajo = caja.y1 + caja.height * 1.3
            for o in otras:
                if o.y0 >= caja.y1 - 1 and o.x0 < centro + mitad and o.x1 > centro - mitad:
                    abajo = min(abajo, o.y0 - 1)
            # Ni del recuadro que lo contiene (el panel blanco de los QR, el marco de un esquema).
            for r in recuadros:
                if r.contains(caja):
                    abajo = min(abajo, r.y1 - max(2.5, caja.height * 0.25))  # sin tocar el trazo del marco
            cajas[(0, i)] = (centro - mitad, caja.y0 - 1, centro + mitad, max(abajo, caja.y1 + 1))
        y0 = min(c[1] for c in cajas.values())
        y1 = max(c[3] for c in cajas.values())
        salida.append({"caja": (cajas[(0, 0)][0], y0, cajas[(0, len(fila) - 1)][2], y1), "limites": [y0, y1],
                       "columnas": [c[0] for c in cajas.values()], "borde_derecho": cajas[(0, len(fila) - 1)][2],
                       "celdas": {(0, i): [x] for i, x in enumerate(lineas)}, "lineas": lineas, "cajas": cajas,
                       "alineacion": "center"})
    return salida


def detectar(pagina: pymupdf.Page) -> list[dict]:
    """Tablas con filetes horizontales de una página: filas, columnas y las líneas de cada celda."""
    lineas = layout.lineas(pagina)
    encontradas = []
    for grupo in _grupos_de_filetes(_filetes(pagina)):
        x0f, x1f = min(r.x0 for r in grupo), max(r.x1 for r in grupo)
        ys = [r.y0 for r in grupo]
        alto = statistics.median(ln["bbox"][3] - ln["bbox"][1] for ln in lineas) if lineas else 12.0
        # Líneas en la franja de la tabla: de la cabecera (justo encima del primer filete) hacia abajo.
        franja = [ln for ln in lineas if ln["bbox"][0] >= x0f - 60 and ln["bbox"][0] < x1f - 10 and ln["bbox"][2] <= x1f + 15]
        dentro = [ln for ln in franja if ys[0] - alto * 1.6 <= ln["bbox"][1] < ys[-1] - 1]
        if not dentro:
            continue
        columnas = _columnas(dentro)
        if len(columnas) < 2:
            continue  # filetes entre párrafos normales, no una tabla
        # Última fila: líneas seguidas, sin huecos, alineadas con alguna columna.
        posteriores = sorted((ln for ln in franja if ln["bbox"][1] >= ys[-1] - 1 and not any(ln is d for d in dentro)),
                             key=lambda ln: ln["bbox"][1])
        fondo = ys[-1]
        ultima: list[dict] = []
        marco = _marco(pagina, x0f, x1f, ys[-1])
        if marco is not None:
            # Tabla enmarcada: todo lo que hay entre el último filete y el marco es la última fila.
            ultima = [ln for ln in posteriores if ln["bbox"][3] <= marco + 1]
            fondo = max([fondo, *(ln["bbox"][3] for ln in ultima)])
        for ln in posteriores if marco is None else []:
            alineada = any(abs(ln["bbox"][0] - c) <= TOLERANCIA or abs(ln["bbox"][0] - c - 1) <= TOLERANCIA for c in columnas)
            # El primer renglón puede quedar algo separado del filete; luego van seguidos.
            hueco = alto * 1.2 if not ultima else 3
            if not alineada or ln["bbox"][1] - fondo > hueco:
                break
            ultima.append(ln)
            fondo = max(fondo, ln["bbox"][3])
        todas = [trozo for ln in dentro + ultima for trozo in _partir_por_columnas(ln, columnas)]
        arriba = min(ln["bbox"][1] for ln in todas)
        limites = [arriba, *ys, fondo]
        borde_derecho = max(x1f, *(ln["bbox"][2] for ln in todas))
        celdas: dict[tuple[int, int], list[dict]] = {}
        for ln in todas:
            centro = (ln["bbox"][1] + ln["bbox"][3]) / 2
            fila = next((i for i in range(len(limites) - 1) if limites[i] - 1 <= centro <= limites[i + 1] + 1), None)
            col = max((i for i, c in enumerate(columnas) if c <= ln["bbox"][0] + TOLERANCIA), default=0)
            if fila is not None:
                celdas.setdefault((fila, col), []).append(ln)
        filas = {f for f, _ in celdas}
        if len(filas) < 2:
            continue
        encontradas.append({"caja": (columnas[0] - 2, arriba, borde_derecho, fondo), "limites": limites,
                            "columnas": columnas, "borde_derecho": borde_derecho, "celdas": celdas, "lineas": todas})
    return encontradas


# --- Antes de traducir ---------------------------------------------------------------------
def _fuente_dominante(spans: list[dict]) -> str:
    """La fuente de la mayor parte del texto, sin el prefijo de subconjunto («ABCDEF+BookAntiqua»)."""
    pesos: dict[str, int] = {}
    for sp in spans:
        nombre = re.sub(r"^[A-Z]{6}\+", "", sp.get("font", ""))
        pesos[nombre] = pesos.get(nombre, 0) + len(sp["text"].strip())
    return max(pesos, key=pesos.get) if pesos else ""


def _hueco_lista(grupo: list[dict], todas: list[dict], propias: list[dict], x0: float, x1: float) -> float:
    """Hasta dónde puede bajar el último elemento de una lista: la traducción suele ser más larga y, sin
    sitio, la letra se encogía al 70 %. Hasta la siguiente línea de texto de debajo (como mucho tres
    líneas más), sin pisarla."""
    fondo = grupo[-1]["bbox"][3]
    alto = grupo[-1]["bbox"][3] - grupo[-1]["bbox"][1]
    ids = {id(ln) for ln in propias}
    debajo = [ln["bbox"][1] for ln in todas if id(ln) not in ids and ln["bbox"][1] >= fondo - 0.5
              and ln["bbox"][0] < x1 and ln["bbox"][2] > x0]
    return min(min(debajo, default=fondo + alto * 3) - 2, fondo + alto * 3)


def _clave_fragmento(sp: dict) -> tuple[float, ...]:
    return tuple(round(v, 1) for v in sp["bbox"])


def huecos_de_iconos(pagina: pymupdf.Page) -> dict[tuple[float, ...], list[tuple[pymupdf.Rect, int, list[int], str]]]:
    """Iconos dentro de una frase, por fragmento de línea (su caja): [(caja del icono, xref, posiciones de
    los espacios que tapa, texto del fragmento)]. Solo los que se pueden quitar de la copia sin perder
    nada: los de trazos, y las imágenes que en toda la página solo aparecen en huecos del texto (al
    quitarlas se quitan todas sus apariciones; las de fuera de las listas las compone `iconos`)."""
    candidatos = iconos._iconos_de_pagina(pagina)
    if not candidatos:
        return {}
    lineas = [ln for bloque in iconos._lineas_con_texto(pagina) for ln in bloque]
    hallados: list[tuple[pymupdf.Rect, int, dict, list[int]]] = []
    for r, xref in candidatos:  # de menor a mayor: un candidato que pisa uno ya elegido es el mismo icono
        if any(r.intersects(h[0]) for h in hallados):
            continue
        for ln in lineas:
            hueco = iconos._hueco(ln, r)
            if hueco:
                hallados.append((r, xref, *hueco))
                break
    apariciones: dict[int, int] = {}
    for info in pagina.get_image_info(xrefs=True):
        apariciones[info.get("xref", 0)] = apariciones.get(info.get("xref", 0), 0) + 1
    en_hueco: dict[int, int] = {}
    for _r, xref, _sp, _pos in hallados:
        en_hueco[xref] = en_hueco.get(xref, 0) + 1
    salida: dict[tuple[float, ...], list] = {}
    for r, xref, sp, posiciones in hallados:
        if xref and apariciones.get(xref, 0) != en_hueco[xref]:
            continue
        salida.setdefault(_clave_fragmento(sp), []).append((r, xref, posiciones, sp["text"]))
    return salida


def _con_marcas(grupo: list[dict], huecos: dict, n: int) -> tuple[list[dict], list[iconos.Icono]]:
    """Las líneas de un elemento con una marca ⟦n⟧ en el sitio de cada icono, y esos iconos."""
    encontrados = []
    for ln in grupo:
        for sp in ln["spans"]:
            for r, xref, posiciones, texto in huecos.get(_clave_fragmento(sp), []):
                if sp["text"] == texto:  # el mismo fragmento que se midió (si no, sin marca: como antes)
                    encontrados.append((r, xref, sp, posiciones))
    if not encontrados:
        return grupo, []
    lista: list[iconos.Icono] = []
    cambios: dict[int, list[tuple[list[int], int]]] = {}
    for numero, (r, xref, sp, posiciones) in enumerate(sorted(encontrados, key=lambda e: (e[0].y0, e[0].x0)), 1):
        archivo = f"tabla-icono-{xref}.png" if xref else f"tabla-icono-p{n}-{round(r.x0)}-{round(r.y0)}.png"
        lista.append(iconos.Icono(numero, xref, tuple(round(v, 2) for v in r), archivo))
        cambios.setdefault(id(sp), []).append((posiciones, numero))

    def marcado(sp: dict) -> dict:
        texto = sp["text"]
        for posiciones, numero in sorted(cambios.get(id(sp), []), reverse=True):  # de derecha a izquierda
            texto = f"{texto[:posiciones[0]].rstrip()} {iconos.marca(numero)} {texto[posiciones[-1] + 1:].lstrip()}"
        return dict(sp, text=texto) if id(sp) in cambios else sp

    return [dict(ln, spans=[marcado(sp) for sp in ln["spans"]]) for ln in grupo], lista


def tablas_de_pagina(pagina: pymupdf.Page, n: int, con_iconos: bool = False) -> tuple[list[Tabla], list[dict]]:
    """Tablas, índices y listas de una página con la caja de cada celda (donde PyLore escribe su
    traducción). Devuelve también lo detectado en bruto, con las líneas de texto que ocupan. Con
    `con_iconos`, los iconos dentro de la frase de una celda quedan como marcas en su texto."""
    halladas = detectar(pagina)
    for detector in (detectar_sin_filetes, detectar_cuadricula, detectar_indice, detectar_listas, detectar_rotulos):
        halladas += detector(pagina, [pymupdf.Rect(h["caja"]) for h in halladas])
    huecos = huecos_de_iconos(pagina) if con_iconos and halladas else {}
    tablas = []
    todas = [ln for ln in layout.lineas(pagina) if _texto(ln)] if any(h.get("lista") for h in halladas) else []
    for h in halladas:
        tipo = "lista" if h.get("lista") else "indice" if h.get("numeros") else "tabla"
        t = Tabla(pagina=n, caja=tuple(h["caja"]), tipo=tipo)
        lim, cols = h["limites"], h["columnas"]
        imagenes = [pymupdf.Rect(i["bbox"]) for i in pagina.get_image_info()] if h.get("lista") else []
        # Una imagen que queda detrás de alguna línea de la lista es un fondo (la textura de la página), no
        # una ilustración al lado: no estrecha ningún elemento.
        imagenes = [im for im in imagenes if not any(im.intersects(pymupdf.Rect(ln["bbox"])) for ln in h["lineas"])]
        for (fila, col), lns in sorted(h["celdas"].items()):
            derecha = cols[col + 1] - 3 if col + 1 < len(cols) else h["borde_derecho"]
            # En una lista cada línea es un elemento salvo las que continúan el anterior.
            if h.get("leyenda"):  # título y descripción: la descripción es un solo párrafo (así puede crecer hacia abajo)
                ordenadas = sorted(lns, key=lambda ln: ln["bbox"][1])
                elementos = [ordenadas[:1], ordenadas[1:]]
            else:
                elementos = (_elementos_de_lista(lns) if h.get("lista") else _elementos(lns, derecha, derecha - cols[col]))
            vecinas = h["celdas"].get((fila, col + 1), [])
            for e, grupo in enumerate(elementos):
                der = derecha
                y0g, y1g = grupo[0]["bbox"][1], grupo[-1]["bbox"][3]
                if col + 1 < len(cols) and any(ln["bbox"][2] > cols[col + 1] + TOLERANCIA for ln in grupo) and not any(
                        ln["bbox"][1] < y1g - 1 and ln["bbox"][3] > y0g + 1 for ln in vecinas):
                    der = h["borde_derecho"]  # texto que ocupa varias columnas («Level: 2  Range: …»)
                # Un elemento de lista no invade la ilustración que tenga a la derecha (no un icono dentro de
                # sus líneas, como la mano de «certain points (✋) on the track»).
                fin_texto = max(ln["bbox"][2] for ln in grupo)
                for im in imagenes:
                    if im.x0 >= fin_texto - 2 and im.y0 < y1g and im.y1 > y0g:
                        der = min(der, im.x0 - 3)
                # Cada elemento empieza a la altura de su primera línea (no en el filete de la fila):
                # así no pisa un título de la misma fila que vaya encima.
                arriba = max(lim[fila] + 0.5, grupo[0]["bbox"][1] - 2) if e == 0 else grupo[0]["bbox"][1] - 0.5
                abajo = elementos[e + 1][0]["bbox"][1] - 0.5 if e + 1 < len(elementos) else lim[fila + 1] - 1.5
                if h.get("lista") and e + 1 == len(elementos):
                    abajo = max(abajo, _hueco_lista(grupo, todas, h["lineas"], x0=cols[col], x1=der))
                spans = [sp for ln in grupo for sp in ln["spans"]]
                marcado, iconos_celda = (grupo, []) if h.get("numeros") else _con_marcas(grupo, huecos, n)
                x0 = h.get("sangrias", {}).get(fila, cols[col])
                caja = h["cajas"][(fila, col)] if "cajas" in h else (x0, arriba, der, max(abajo, arriba + 4))
                t.celdas.append(Celda(
                    fila=fila, columna=col, caja=caja, alineacion=h.get("alineacion", "left"),
                    numero=h.get("numeros", {}).get(fila, ""), guia=h.get("guias", {}).get(fila, "."),
                    fuente=_fuente_dominante(spans),
                    original=layout.a_html(marcado), tamano=round(layout.tamano_dominante(spans), 1),
                    color=statistics.mode(sp["color"] for sp in spans), elemento=e, iconos=iconos_celda,
                ))
        tablas.append(t)
    return tablas, halladas


def preparar(pdf: Path, destino: Path, paginas: list[int], carpeta_iconos: Path | None = None) -> list[Tabla]:
    """Copia de `pdf` sin el texto de sus tablas, índices y listas (los traduce y compone PyLore).
    Con `carpeta_iconos`, los iconos dentro de la frase de una celda se guardan ahí y se quitan también
    de la copia (los dibuja PyLore dentro de la traducción). Devuelve lo encontrado; si no hay nada, no
    se escribe `destino`."""
    tablas: list[Tabla] = []
    doc = pymupdf.open(pdf)
    try:
        for n in paginas:
            pagina = doc[n - 1]
            halladas_t, halladas = tablas_de_pagina(pagina, n, con_iconos=carpeta_iconos is not None)
            con_icono = [i for t in halladas_t for c in t.celdas for i in c.iconos]
            if con_icono and carpeta_iconos is not None:
                con_icono = _guardar_iconos(doc, n, halladas_t, carpeta_iconos)
            for h in halladas:
                for ln in h["lineas"]:
                    pagina.add_redact_annot(pymupdf.Rect(ln["bbox"]))
            tablas += halladas_t
            if halladas:
                pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            if con_icono:
                _quitar_iconos(doc, pagina, con_icono)
        if tablas:
            doc.save(destino, garbage=4, deflate=True)
            log.info("Tablas: %d (PyLore las traduce por celdas).", len(tablas))
        return tablas
    finally:
        doc.close()


def _guardar_iconos(doc: pymupdf.Document, n: int, tablas: list[Tabla], carpeta: Path) -> list[iconos.Icono]:
    """Guarda el PNG de cada icono de las celdas (antes de tocar la página). Un icono que no se puede
    guardar se queda en su sitio: se quita su marca, como si no se hubiera encontrado."""
    guardados = []
    for t in tablas:
        for c in t.celdas:
            for i in list(c.iconos):
                try:
                    if i.xref:
                        iconos._guardar_png(doc, i.xref, carpeta / i.archivo)
                    else:
                        iconos._guardar_vectorial(doc, n, pymupdf.Rect(i.caja), carpeta / i.archivo)
                    guardados.append(i)
                except Exception:  # noqa: BLE001 - sin su imagen, el icono se queda donde estaba (como antes)
                    log.exception("No se pudo guardar el icono de una lista de la página %d.", n)
                    c.iconos.remove(i)
                    c.original = re.sub(r"\s*" + re.escape(iconos.marca(i.numero)) + r"\s*", " ", c.original)
    return guardados


def _quitar_iconos(doc: pymupdf.Document, pagina: pymupdf.Page, lista: list[iconos.Icono]) -> None:
    """Quita de la copia los iconos de las celdas: los de trazos tapándolos (solo lo que cae entero dentro)
    y las imágenes por su nombre (con todas sus apariciones en la página: `huecos_de_iconos` solo acepta
    las que aparecen únicamente en huecos del texto)."""
    vectoriales = [i for i in lista if not i.xref]
    for i in vectoriales:
        pagina.add_redact_annot(iconos._zona_vectorial(pagina, pymupdf.Rect(i.caja)))
    if vectoriales:
        pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                text=pymupdf.PDF_REDACT_TEXT_NONE)
    xrefs = {i.xref for i in lista if i.xref}  # del mismo documento: se detectaron en esta copia
    if xrefs:
        todas = [pymupdf.Rect(info["bbox"]) for info in pagina.get_image_info(xrefs=True) if info.get("xref") in xrefs]
        iconos._quitar_iconos(doc, pagina, iconos._nombres_en_copia(pagina, todas))


def guardar(tablas: list[Tabla], ruta: Path) -> None:
    ruta.write_text(json.dumps([asdict(t) for t in tablas], ensure_ascii=False), encoding="utf-8")


def cargar(ruta: Path) -> list[Tabla]:
    try:
        return [Tabla(pagina=d["pagina"], caja=tuple(d["caja"]), tipo=d.get("tipo", "tabla"),
                      celdas=[Celda(**{**c, "caja": tuple(c["caja"]),
                                       "iconos": [iconos.Icono(**{**i, "caja": tuple(i["caja"])}) for i in c.get("iconos", [])]})
                              for c in d["celdas"]])
                for d in json.loads(ruta.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError, KeyError):
        return []


# --- Traducción (una petición por tramo) ---------------------------------------------------
def _id(t: Tabla, c: Celda) -> str:
    return f"{t.clave}-f{c.fila}-c{c.columna}" + (f"-e{c.elemento}" if c.elemento else "")


def prompt_traduccion(tablas: list[Tabla], nombre_destino: str) -> str:
    entradas = [{"id": _id(t, c), "input": c.original} for t in tablas for c in t.celdas]
    return (
        f"Translate each item's 'input' into {nombre_destino}, following all the rules above. The items are the cells "
        "of a table (a header row and rows such as 'roll | result'; a cell holding a list has one item per entry); translate each item on its own, keep it as short "
        "as the original, and keep the <i> and <b> tags around the same words. "
        + ("Some items have small icons inside the text, written as markers like ⟦1⟧ or ⟦2⟧: keep every marker exactly "
           "once, unchanged, placed where the icon belongs in the translated sentence (next to the same words as in the original). "
           if any(c.iconos for t in tablas for c in t.celdas) else "")
        + 'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def leer_traducciones(respuesta: str, tablas: list[Tabla]) -> dict[str, str]:
    validos = {_id(t, c) for t in tablas for c in t.celdas}
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return {}
    return {d["id"]: d["output"].strip() for d in (datos if isinstance(datos, list) else [])
            if isinstance(d, dict) and d.get("id") in validos and isinstance(d.get("output"), str)}


# --- Después de traducir --------------------------------------------------------------------
@dataclass
class _Letra:
    """Con qué se escribe una tabla: carpeta de las fuentes, su @font-face y el archivo de cada estilo
    (para medir el ancho de una entrada de índice)."""
    carpeta: Path | None
    css: str
    archivos: dict[str, Path] = field(default_factory=dict)


def _letra_noto() -> _Letra:
    carpeta, css = layout.fuentes_serif()
    archivos = {e: carpeta / f"NotoSerif-{n}.ttf" for e, n in (("regular", "Regular"), ("bold", "Bold"))} if carpeta else {}
    return _Letra(carpeta, css, archivos)


def _ancho_texto(html_texto: str, tamano: float, letra: _Letra | None) -> float:
    """Ancho aproximado del texto en una línea (con la negrita si la lleva)."""
    plano = html.unescape(re.sub(r"<[^>]+>", "", html_texto))
    negrita = "<b>" in html_texto
    archivos = letra.archivos if letra else {}
    archivo = archivos.get("bold" if negrita else "regular") or archivos.get("regular")
    fuente = None
    if archivo and archivo.is_file():
        try:
            fuente = pymupdf.Font(fontfile=str(archivo))
        except Exception:  # noqa: BLE001 - archivo de fuente ilegible: se mide con la de serie
            fuente = None
    fuente = fuente or pymupdf.Font("tibo" if negrita else "tiro")
    return fuente.text_length(plano, fontsize=tamano)


def _contenido(c: Celda, texto: str, tamano: float, letra: _Letra | None) -> str:
    """Lo que se escribe en la celda: el texto y, en un índice, los puntos guía y el número de página."""
    if not c.numero:
        return texto
    ancho = c.caja[2] - c.caja[0]
    guia = c.guia or "."
    paso = _ancho_texto(guia, tamano, letra)
    libre = ancho - _ancho_texto(texto, tamano, letra) - _ancho_texto(f" {c.numero}", tamano, letra) - paso * 2
    return f"{texto} {(guia * max(3, int(libre / paso))).strip()} {c.numero}"


def _con_iconos(c: Celda, texto: str, tamano: float, carpeta_iconos: Path | None) -> tuple[str, list[iconos.Icono]]:
    """El texto de la celda con sus iconos dentro (a la altura de la letra) y los que perdieron su marca.
    Sin la carpeta de los iconos, el texto sin marcas."""
    if not c.iconos:
        return texto, []
    if carpeta_iconos is None:
        return re.sub(r"\s{2,}", " ", iconos.sin_marcas(texto)).strip(), []
    return iconos.html_con_iconos(texto, c.iconos, tamano)


def _carpetas(c: Celda, letra: _Letra, carpeta_iconos: Path | None) -> Path | list[Path | None] | None:
    return [letra.carpeta, carpeta_iconos] if c.iconos and carpeta_iconos is not None else letra.carpeta


def _cabe_celda(c: Celda, texto: str, tamano: float, letra: _Letra, carpeta_iconos: Path | None = None) -> bool:
    if c.numero:  # una entrada de índice va en una sola línea, con sitio para tres puntos y el número
        ancho = c.caja[2] - c.caja[0]
        return _ancho_texto(f"{texto} ... {c.numero}", tamano, letra) <= ancho
    cuerpo = _con_iconos(c, texto, tamano, carpeta_iconos)[0]
    return layout.cabe(layout.html_parrafo(cuerpo, tamano, c.color, letra.css, alineacion=c.alineacion), [pymupdf.Rect(c.caja)],
                       _carpetas(c, letra, carpeta_iconos))


def _letra_de(t: Tabla, textos: list[str], del_pdf: dict, sistema: dict, carpeta: Path | None, plan: dict | None = None) -> _Letra | None:
    """La fuente del original para toda la tabla (la de la mayoría de sus celdas), si está en el PDF o en
    el equipo y tiene todas las letras de la traducción; si no, None (se escribe en Noto)."""
    from . import fonts

    pesos: dict[str, int] = {}
    for c in t.celdas:
        if c.fuente:
            pesos[c.fuente] = pesos.get(c.fuente, 0) + len(c.original)
    if not pesos or carpeta is None:
        return None
    nombre = max(pesos, key=pesos.get)
    if nombre.startswith(("Noto", "NotoS")):
        return None
    todo = "".join(textos) + "0123456789."
    familia = fonts.de_plan(plan, nombre, html.unescape(re.sub(r"<[^>]+>", "", todo)), fonts._estilos_html(todo), del_pdf, sistema)
    if familia is None:
        return None
    return _Letra(carpeta, fonts.css(familia, carpeta), {e: carpeta / f"{fonts.normalizar(familia.nombre)}-{e}{r.suffix.lower()}"
                                                       for e, r in familia.archivos.items()})


def restaurar(pdf_traducido: Path, tablas_por_indice: dict[int, list[Tabla]], traducciones: dict[str, str],
              original: Path | None = None, carpeta_fuentes: Path | None = None, plan: dict | None = None,
              carpeta_iconos: Path | None = None) -> int:
    """Escribe las celdas traducidas de cada tabla en el PDF traducido. Si falta la traducción de una
    celda se escribe la original (nunca queda vacía). Con `original` y `carpeta_fuentes`, cada tabla se
    escribe con la fuente del original (o la más parecida del equipo); con `carpeta_iconos`, los iconos
    de dentro de la frase van donde quede su marca. Devuelve cuántas se componen."""
    if not tablas_por_indice:
        return 0
    from . import fonts

    noto = _letra_noto()
    del_pdf: dict = {}
    sistema: dict = {}
    if original is not None and carpeta_fuentes is not None:
        try:
            with pymupdf.open(original) as orig:
                paginas = sorted({t.pagina for ts in tablas_por_indice.values() for t in ts})
                del_pdf = fonts.extraer_del_pdf(orig, paginas, carpeta_fuentes / "pdf")
            sistema = fonts.indice_sistema()
        except Exception:  # noqa: BLE001 - sin las fuentes del original se escribe en Noto, como antes
            log.exception("No se pudieron leer las fuentes del original para las tablas.")
    hechas = 0
    with pymupdf.open(pdf_traducido) as doc:
        for indice, tablas in tablas_por_indice.items():
            if indice >= doc.page_count:
                continue
            pagina = doc[indice]
            for t in tablas:
                try:
                    textos = [traducciones.get(_id(t, c)) or c.original for c in t.celdas]
                    letra = noto
                    if del_pdf or sistema:
                        try:
                            letra = _letra_de(t, [iconos.sin_marcas(x) for x in textos], del_pdf, sistema, carpeta_fuentes, plan) or noto
                        except Exception:  # noqa: BLE001
                            log.exception("No se pudo elegir la fuente de la tabla de la página %d", t.pagina)
                    # Tamaño que cabe en cada celda; luego toda la tabla usa la menor reducción, para que
                    # ningún párrafo ni ninguna fila salga con letra de otro tamaño.
                    escala = 1.0
                    for c, texto in zip(t.celdas, textos, strict=True):
                        tamano = c.tamano
                        while tamano > c.tamano * REDUCCION_MAXIMA and not _cabe_celda(c, texto, tamano, letra, carpeta_iconos):
                            tamano -= 0.25
                        escala = min(escala, tamano / c.tamano)
                    for c, texto in zip(t.celdas, textos, strict=True):
                        tamano = round(c.tamano * escala, 2)
                        cuerpo, perdidos = _con_iconos(c, texto, tamano, carpeta_iconos)
                        layout.dibujar_texto(pagina, layout.html_parrafo(_contenido(c, cuerpo, tamano, letra), tamano, c.color, letra.css,
                                                                         alineacion=c.alineacion), [pymupdf.Rect(c.caja)],
                                             _carpetas(c, letra, carpeta_iconos))
                        for i in perdidos:  # sin su marca: en su sitio, como estaba
                            pagina.insert_image(pymupdf.Rect(i.caja), filename=str(carpeta_iconos / i.archivo), overlay=True)
                        if perdidos:
                            log.warning("Tabla %s: %d icono(s) sin marca en la traducción; se dejan en su sitio original.",
                                        t.clave, len(perdidos))
                    hechas += 1
                except Exception:  # noqa: BLE001 - una tabla que falla no estropea la página
                    log.exception("No se pudo componer la tabla de la página %d", t.pagina)
        if hechas:
            temporal = pdf_traducido.with_suffix(".tables.pdf")
            doc.save(temporal, garbage=4, deflate=True)
    if hechas:
        temporal.replace(pdf_traducido)
    return hechas
