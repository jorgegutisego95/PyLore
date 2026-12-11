"""Párrafos que BabelDOC dejó sin traducir.

A veces el motor se salta un párrafo entero (texto dentro de una ilustración, una columna que tomó
por figura, o el texto girado de una hoja apaisada para los jugadores): en el PDF traducido sigue igual que en el original. Tras
cada tramo, PyLore busca esos párrafos (los que aparecen tal cual en la página original y tienen
prosa), los traduce en una sola petición y los escribe en su sitio, como una corrección a mano.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from . import layout

log = logging.getLogger(__name__)

MINIMO_PALABRAS = 4  # palabras de prosa (en minúscula, de 3 letras o más): «Straw Golem: Init +0» no cuenta
_RE_PROSA = re.compile(r"\b[a-záéíóúñàèçäöüß]{3,}\b")


@dataclass
class Pendiente:
    indice: int  # página dentro del PDF del tramo (base 0)
    caja: tuple[float, float, float, float]
    html: str
    giro: int = 0  # 90 o 270 si el texto va girado (hojas apaisadas)

    @property
    def clave(self) -> str:
        return f"{self.indice}:{','.join(f'{v:.1f}' for v in self.caja)}"


def _normal(texto: str) -> str:
    """Texto comparable: sin guiones de partir palabras, sin etiquetas y con un espacio entre palabras."""
    texto = re.sub(r"<[^>]+>", "", texto).replace("­", "")
    texto = re.sub(r"(\w)-\s*(\w)", r"\1\2", texto)  # «human-oid», «human- oid» y «humanoid» son lo mismo
    return re.sub(r"\s+", " ", texto).strip().lower()


# Texto girado (hojas apaisadas para los jugadores): BabelDOC lo salta. `dir` de la línea → giro con
# el que se vuelve a colocar el texto compuesto en horizontal (`show_pdf_page(..., rotate=giro)`).
_GIROS = {(0, -1): 90, (0, 1): 270}


def _giro(linea: dict) -> int | None:
    """0 si la línea es horizontal, 90 o 270 si va girada; None para otros ángulos (no se tocan)."""
    dx, dy = round(linea["dir"][0]), round(linea["dir"][1])
    if abs(linea["dir"][1]) <= 0.01:
        return 0
    return _GIROS.get((dx, dy))


def _en_marco(caja: pymupdf.Rect, giro: int, pagina: pymupdf.Rect) -> pymupdf.Rect:
    """La caja de una línea vista como si el texto fuera horizontal (las líneas siguientes, debajo)."""
    if giro == 90:  # se lee de abajo arriba; la línea siguiente va a la derecha
        return pymupdf.Rect(pagina.height - caja.y1, caja.x0, pagina.height - caja.y0, caja.x1)
    if giro == 270:  # se lee de arriba abajo; la línea siguiente va a la izquierda
        return pymupdf.Rect(caja.y0, pagina.width - caja.x1, caja.y1, pagina.width - caja.x0)
    return caja


def _agrupar(lineas: list[tuple[dict, pymupdf.Rect]]) -> list[list[dict]]:
    """Junta en párrafos las líneas seguidas (misma columna, sin hueco). Algunos PDF guardan cada
    línea en su propio bloque; una línea que empieza en negrita tras un punto abre otra entrada
    («Clay Golem:»)."""
    grupos: list[list[dict]] = []
    previo = None
    for ln, caja in lineas:
        if ln is None:  # corte: texto ya traducido entre medias
            previo = None
            continue
        alto = caja.height
        primero = next(s for s in ln["spans"] if s["chars"])
        entrada_nueva = layout.estilo(primero)[1] and bool(grupos) and layout._texto(grupos[-1][-1]).rstrip()[-1:] in ".!?"
        if previo is not None and abs(caja.x0 - previo.x0) < alto * 2 and -alto * 0.5 <= caja.y0 - previo.y1 < alto * 0.6 \
                and not entrada_nueva:
            grupos[-1].append(ln)
        else:
            grupos.append([ln])
        previo = caja
    return grupos


def sin_traducir(pagina: pymupdf.Page, original: pymupdf.Page) -> list[tuple[pymupdf.Rect, str, int]]:
    """Párrafos de `pagina` que siguen tal cual en `original`: (recuadro, HTML, giro)."""
    from .. import corrections

    texto_original = _normal(" ".join(layout._texto(ln) for b in layout._lineas(original) for ln in b))
    if not texto_original:
        return []
    # Horizontal: se mira párrafo a párrafo (más seguro); girado, línea a línea (cada línea suele ser
    # un bloque y los párrafos del PDF no sirven).
    horizontales: list[tuple[dict | None, pymupdf.Rect | None]] = []
    for lineas in corrections._parrafos(pagina):
        if any(_giro(ln) != 0 for ln in lineas) or _normal(layout._html_parrafo(lineas, set())) not in texto_original:
            horizontales.append((None, None))
            continue
        horizontales += [(ln, pymupdf.Rect(ln["bbox"])) for ln in lineas]
    grupos = [(g, 0) for g in _agrupar(horizontales)]
    for giro in (90, 270):
        giradas: list[tuple[dict | None, pymupdf.Rect | None]] = []
        for bloque in layout._lineas(pagina):
            for ln in bloque:
                if _giro(ln) != giro:
                    continue
                if _normal(layout._texto(ln)).rstrip("-") in texto_original:  # «human-» | «oid lump»
                    giradas.append((ln, _en_marco(pymupdf.Rect(ln["bbox"]), giro, pagina.rect)))
                else:
                    giradas.append((None, None))
        grupos += [(g, giro) for g in _agrupar(giradas)]
    salida = []
    for todas, giro in grupos:
        html_texto = layout._html_parrafo(todas, set())
        if len(_RE_PROSA.findall(_normal(html_texto))) >= MINIMO_PALABRAS:
            salida.append((corrections._caja(todas), html_texto, giro))
    return salida


def lineas_giradas_en(pagina: pymupdf.Page, caja: pymupdf.Rect, giro: int) -> list[dict]:
    return [ln for b in layout._lineas(pagina) for ln in b
            if _giro(ln) == giro and caja.contains((pymupdf.Rect(ln["bbox"]).tl + pymupdf.Rect(ln["bbox"]).br) * 0.5)]


def escribir_girado(pagina: pymupdf.Page, caja: pymupdf.Rect, nuevo_html: str, giro: int) -> float:
    """Sustituye el texto girado de `caja` por `nuevo_html`, compuesto en horizontal y colocado con el
    mismo giro. Reduce la letra hasta el 60 % si hace falta; si ni así cabe, `TextoNoCabe`."""
    import io
    import statistics

    from .. import corrections

    lineas = lineas_giradas_en(pagina, caja, giro)
    if not lineas:
        raise ValueError("No se encuentra ese texto en la página (¿ha cambiado?).")
    spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
    tamano = statistics.median(s["size"] for s in spans)
    color = statistics.mode(s["color"] for s in spans)
    carpeta, css = layout._fuentes_noto("Sans" if any("Sans" in s["font"] for s in spans) else "Serif")
    marco = pymupdf.Rect(0, 0, caja.height, caja.width)  # el recuadro, girado a horizontal
    t = tamano
    while not layout.cabe(layout.html_parrafo(nuevo_html, t, color, css, alineacion="left"), [marco], carpeta):
        t -= 0.2
        if t < tamano * corrections.REDUCCION_MAXIMA:
            raise corrections.TextoNoCabe("El texto no cabe en el hueco ni reduciendo la letra.")
    for ln in lineas:
        r = pymupdf.Rect(ln["bbox"])
        margen = r.width * 0.25  # en texto girado el grosor de la línea es su anchura
        pagina.add_redact_annot(pymupdf.Rect(r.x0 + margen, r.y0, r.x1 - margen, r.y1))
    pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    memoria = io.BytesIO()
    escritor = pymupdf.DocumentWriter(memoria)
    dispositivo = escritor.begin_page(marco)
    historia = layout.crear_historia(layout.html_parrafo(nuevo_html, t, color, css, alineacion="left"), carpeta)
    historia.place(marco)
    historia.draw(dispositivo)
    escritor.end_page()
    escritor.close()
    with pymupdf.open("pdf", memoria.getvalue()) as temporal:
        pagina.show_pdf_page(caja, temporal, 0, rotate=giro)
    return round(t, 2)


def buscar(mono: Path, original: Path, paginas: list[int]) -> list[Pendiente]:
    """Párrafos sin traducir del PDF `mono`, cuya página i es la `paginas[i]` (base 1) del original."""
    salida = []
    with pymupdf.open(mono) as doc, pymupdf.open(original) as orig:
        for i, n in enumerate(paginas):
            if i < doc.page_count and 1 <= n <= orig.page_count:
                salida += [Pendiente(i, tuple(round(v, 2) for v in caja), h, g) for caja, h, g in sin_traducir(doc[i], orig[n - 1])]
    return salida


def prompt_traduccion(pendientes: list[Pendiente], nombre_destino: str) -> str:
    entradas = [{"id": p.clave, "input": p.html} for p in pendientes]
    return (
        f"Translate each item's 'input' into {nombre_destino}, following all the rules above. The items are "
        "paragraphs of the same page that were left untranslated; translate each one completely and keep the "
        "<i> and <b> tags around the same words. "
        'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def leer_traducciones(respuesta: str, pendientes: list[Pendiente]) -> dict[str, str]:
    validos = {p.clave for p in pendientes}
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return {}
    return {d["id"]: d["output"].strip() for d in (datos if isinstance(datos, list) else [])
            if isinstance(d, dict) and d.get("id") in validos and isinstance(d.get("output"), str) and d["output"].strip()}


def escribir(mono: Path, pendientes: list[Pendiente], traducciones: dict[str, str]) -> int:
    """Escribe en `mono` los párrafos traducidos. Los que no caben ni reduciendo la letra se quedan."""
    from .. import corrections

    hechos = 0
    with pymupdf.open(mono) as doc:
        for p in pendientes:
            nuevo = traducciones.get(p.clave)
            if not nuevo or p.indice >= doc.page_count:
                continue
            try:
                if p.giro:
                    escribir_girado(doc[p.indice], pymupdf.Rect(p.caja), corrections.sanear(nuevo), p.giro)
                else:
                    corrections.corregir_pagina(doc[p.indice], pymupdf.Rect(p.caja), corrections.sanear(nuevo), varios=True)
                hechos += 1
            except (corrections.TextoNoCabe, ValueError) as exc:
                log.info("Párrafo sin traducir de la página %d no recompuesto: %s", p.indice + 1, exc)
        if hechos:
            temporal = mono.with_name(mono.name + ".rescue.tmp")
            doc.save(temporal, garbage=3, deflate=True)
    if hechos:
        temporal.replace(mono)
        log.info("Párrafos que el motor dejó sin traducir, traducidos aparte: %d.", hechos)
    return hechos
