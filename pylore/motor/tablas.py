"""Tablas sin bordes verticales (filas separadas por filetes horizontales): se traducen por celdas.

BabelDOC no reconoce como tabla la que solo tiene líneas horizontales entre filas (muy habitual en
los manuales de rol: «Tirada | Resultado») y funde todas sus celdas en un párrafo. PyLore las trata
como las capitales decorativas:

1. **Antes de traducir** (`preparar`): las detecta por sus filetes horizontales (al menos tres,
   iguales y apilados), reconstruye filas y columnas con la posición del texto y quita ese texto de
   la copia que traduce BabelDOC (los filetes se quedan).
2. **Después de cada tramo**: el motor traduce todas las celdas en una sola petición y `restaurar`
   escribe cada una en su celda, con la letra de la página y reduciéndola si no cabe.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from . import texto_pdf

log = logging.getLogger("pylore.motor.tablas")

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


@dataclass
class Tabla:
    pagina: int  # 1-based
    caja: tuple[float, float, float, float]
    celdas: list[Celda] = field(default_factory=list)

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
    if ln["bbox"][1] - previa["bbox"][3] > alto * 0.6:
        return False  # hueco vertical: otro elemento
    if antes.endswith(("-", "\u00ad", ",", ";", "(", "/", "\u2014", "\u2013", "&")) or ahora[0].islower():
        return True
    if ahora[0] in "([\"\u201c\u00ab" or not ahora[0].isalpha() and not antes.endswith((".", ":", "!", "?")):
        return True
    ultima_palabra = antes.split()[-1]
    if ultima_palabra.isalpha() and ultima_palabra.islower() and len(ultima_palabra) <= 3:
        return True  # «Ball of» / «Yarn»: una línea no acaba en «of», «the», «and»…
    # En una celda con forma de párrafo, una línea llena que no acaba en punto sigue en la siguiente
    # (un nombre propio a principio de línea). En una lista, cada línea en mayúscula es otro elemento.
    return parrafo and _llena(previa, derecha, ancho) and not antes.endswith((".", ":", "!", "?"))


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


def _marco(pagina: pymupdf.Page, x0: float, x1: float, y_ultimo: float) -> float | None:
    """Fondo del recuadro que encierra la tabla (si lo hay): el último grupo de filas llega hasta él."""
    fondos = []
    for d in pagina.get_drawings():
        r = d["rect"]
        if r.x0 <= x0 + TOLERANCIA and r.x1 >= x1 - TOLERANCIA and r.y0 < y_ultimo and r.y1 > y_ultimo + 6 and r.height > 20:
            fondos.append(r.y1)
    return min(fondos) if fondos else None


def detectar(pagina: pymupdf.Page) -> list[dict]:
    """Tablas con filetes horizontales de una página: filas, columnas y las líneas de cada celda."""
    lineas = texto_pdf.lineas(pagina)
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
def preparar(pdf: Path, destino: Path, paginas: list[int]) -> list[Tabla]:
    """Copia de `pdf` sin el texto de sus tablas con filetes (los traduce y compone PyLore). Devuelve
    las tablas encontradas; si no hay ninguna, no se escribe `destino`."""
    tablas: list[Tabla] = []
    doc = pymupdf.open(pdf)
    try:
        for n in paginas:
            pagina = doc[n - 1]
            halladas = detectar(pagina)
            for h in halladas:
                t = Tabla(pagina=n, caja=tuple(h["caja"]))
                lim, cols = h["limites"], h["columnas"]
                for (fila, col), lns in sorted(h["celdas"].items()):
                    derecha = cols[col + 1] - 3 if col + 1 < len(cols) else h["borde_derecho"]
                    elementos = _elementos(lns, derecha, derecha - cols[col])
                    for e, grupo in enumerate(elementos):
                        arriba = lim[fila] + 0.5 if e == 0 else grupo[0]["bbox"][1] - 0.5
                        abajo = elementos[e + 1][0]["bbox"][1] - 0.5 if e + 1 < len(elementos) else lim[fila + 1] - 0.5
                        spans = [sp for ln in grupo for sp in ln["spans"]]
                        t.celdas.append(Celda(
                            fila=fila, columna=col, caja=(cols[col], arriba, derecha, max(abajo, arriba + 4)),
                            original=texto_pdf.a_html(grupo), tamano=round(statistics.median(sp["size"] for sp in spans), 1),
                            color=statistics.mode(sp["color"] for sp in spans), elemento=e,
                        ))
                for ln in h["lineas"]:
                    pagina.add_redact_annot(pymupdf.Rect(ln["bbox"]))
                tablas.append(t)
            if halladas:
                pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        if tablas:
            doc.save(destino, garbage=3, deflate=True)
            log.info("Tablas con filetes: %d (PyLore las traduce por celdas).", len(tablas))
        return tablas
    finally:
        doc.close()


def guardar(tablas: list[Tabla], ruta: Path) -> None:
    ruta.write_text(json.dumps([asdict(t) for t in tablas], ensure_ascii=False), encoding="utf-8")


def cargar(ruta: Path) -> list[Tabla]:
    try:
        return [Tabla(pagina=d["pagina"], caja=tuple(d["caja"]),
                      celdas=[Celda(**{**c, "caja": tuple(c["caja"])}) for c in d["celdas"]])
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
        'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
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
def restaurar(pdf_traducido: Path, tablas_por_indice: dict[int, list[Tabla]], traducciones: dict[str, str]) -> int:
    """Escribe las celdas traducidas de cada tabla en el PDF traducido. Si falta la traducción de una
    celda se escribe la original (nunca queda vacía). Devuelve cuántas tablas se componen."""
    if not tablas_por_indice:
        return 0
    carpeta, css = texto_pdf.fuentes_serif()
    hechas = 0
    with pymupdf.open(pdf_traducido) as doc:
        for indice, tablas in tablas_por_indice.items():
            if indice >= doc.page_count:
                continue
            pagina = doc[indice]
            tamanos = [s["size"] for b in pagina.get_text("dict")["blocks"] for ln in b.get("lines", [])
                       for s in ln["spans"] if len(s["text"].strip()) > 3]
            tamano_pagina = statistics.median(tamanos) if tamanos else None
            for t in tablas:
                try:
                    # Tamaño que cabe en cada celda; luego cada columna usa el menor de los suyos, para
                    # que una lista no salga con letras de tamaños distintos.
                    escala: dict[int, float] = {}
                    for c in t.celdas:
                        texto = traducciones.get(_id(t, c)) or c.original
                        tamano = min(c.tamano, tamano_pagina or c.tamano)
                        while tamano > c.tamano * REDUCCION_MAXIMA and not texto_pdf.cabe(
                                texto_pdf.html_parrafo(texto, tamano, c.color, css, alineacion="left"), [pymupdf.Rect(c.caja)], carpeta):
                            tamano -= 0.25
                        escala[c.columna] = min(escala.get(c.columna, 1.0), tamano / c.tamano)
                    for c in t.celdas:
                        texto = traducciones.get(_id(t, c)) or c.original
                        tamano = round(c.tamano * escala[c.columna], 2)
                        texto_pdf.dibujar_texto(pagina, texto_pdf.html_parrafo(texto, tamano, c.color, css, alineacion="left"),
                                                [pymupdf.Rect(c.caja)], carpeta)
                    hechas += 1
                except Exception:  # noqa: BLE001 - una tabla que falla no estropea la página
                    log.exception("No se pudo componer la tabla de la página %d", t.pagina)
        if hechas:
            temporal = pdf_traducido.with_suffix(".tablas.pdf")
            doc.save(temporal, garbage=3, deflate=True)
    if hechas:
        temporal.replace(pdf_traducido)
    return hechas
