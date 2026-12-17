"""Iconos dentro del texto («cuando alcances ciertos puntos (✋) en el medidor…»).

En muchos manuales el icono es una imagen aparte colocada sobre un hueco de espacios de la frase. Al
traducir, la frase cambia de largo y se recoloca, pero la imagen se queda donde estaba y tapa palabras.

PyLore aparta esos párrafos antes de BabelDOC (quita su texto y el icono de la copia que traduce), los
traduce con una marca en el sitio del icono (⟦1⟧, ⟦2⟧…) y los compone en su sitio con el icono dentro
de la línea, donde haya quedado la marca. Si el modelo pierde una marca, ese icono vuelve a su sitio
original (como antes).
"""

from __future__ import annotations

import html
import io
import json
import logging
import math
import re
import struct
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from . import layout

log = logging.getLogger(__name__)

LADO_MINIMO, LADO_MAXIMO = 4.0, 30.0  # tamaño de un icono de texto (puntos)
ALTO_ICONO = 1.2  # alto máximo del icono, en tamaños de letra (lo que ocupa una línea)
REDUCCION_MAXIMA = 0.8  # si la traducción no cabe ni creciendo hacia abajo, se reduce hasta el 80 %
_RE_MARCA = re.compile(r"⟦(\d+)⟧")


def marca(n: int) -> str:
    return f"⟦{n}⟧"


@dataclass
class Icono:
    numero: int  # el de su marca en el párrafo
    xref: int
    caja: tuple[float, float, float, float]
    archivo: str  # PNG del icono (con su transparencia), en la carpeta de iconos


@dataclass
class Parrafo:
    pagina: int  # base 1
    indice: int  # orden en la página
    caja: tuple[float, float, float, float]
    original: str  # HTML con <i>/<b> y las marcas de los iconos
    fuente: str
    tamano: float
    color: int
    alineacion: str
    iconos: list[Icono] = field(default_factory=list)

    @property
    def clave(self) -> str:
        return f"p{self.pagina}-{self.indice}"


# ─── Antes de traducir ────────────────────────────────────────────────────────────────────────────

def _lineas_con_texto(pagina: pymupdf.Page) -> list[list[dict]]:
    """Líneas de cada bloque (con sus caracteres y el texto de cada fragmento)."""
    bloques = []
    for b in pagina.get_text("rawdict")["blocks"]:
        lineas = []
        for ln in b.get("lines", []):
            if abs(ln["dir"][1]) > 0.01:
                continue
            for sp in ln["spans"]:
                sp["text"] = "".join(c["c"] for c in sp["chars"])
            if "".join(sp["text"] for sp in ln["spans"]).strip():
                lineas.append(ln)
        if lineas:
            bloques.append(lineas)
    return bloques


def _de_icono(r: pymupdf.Rect) -> bool:
    return LADO_MINIMO < r.width < LADO_MAXIMO and LADO_MINIMO < r.height < LADO_MAXIMO


def _iconos_de_pagina(pagina: pymupdf.Page) -> list[tuple[pymupdf.Rect, int]]:
    """Iconos posibles: imágenes pequeñas dibujadas directamente en la página (con su xref) y grupos
    pequeños de trazos vectoriales que se tocan (xref 0)."""
    directas = {im[0] for im in pagina.get_images(full=True) if im[9] == 0}
    salida = []
    for info in pagina.get_image_info(xrefs=True):
        r = pymupdf.Rect(info["bbox"])
        if info.get("xref") in directas and _de_icono(r):
            salida.append((r, info["xref"]))
    trazos = [pymupdf.Rect(d["rect"]) for d in pagina.get_drawings()
              if d["rect"].width < LADO_MAXIMO and d["rect"].height < LADO_MAXIMO and (d.get("fill") is not None or d.get("color") is not None)]
    imagenes = [ri for ri, x in salida if x]
    vistas = {tuple(r) for r, _x in salida}
    # Cada trazo suelto también cuenta: un círculo rojo encima de una placa más grande es el icono. Los
    # candidatos se solapan; `detectar` prueba primero los más pequeños y descarta los que pisan uno elegido.
    for g in _agrupar_trazos(trazos) + trazos:
        if _de_icono(g) and tuple(g) not in vistas and not any(g.intersects(ri) for ri in imagenes):
            vistas.add(tuple(g))
            salida.append((pymupdf.Rect(g), 0))
    return sorted(salida, key=lambda c: c[0].width * c[0].height)


def _agrupar_trazos(trazos: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    """Cajas de los grupos de trazos que se tocan (a menos de medio punto): un trazo se une a todo grupo
    cuya caja toca, y la caja que resulta vuelve a buscar hasta que no toca ninguno. Salen en el orden en
    que se cerró cada grupo.

    Cada trazo solo mira los grupos de su zona (una rejilla de casillas): una página
    con decenas de miles de trazos (un mapa, una textura) comparaba cada uno con todos los demás y la
    preparación no terminaba."""
    lado = 6.0  # casillas pequeñas: en una trama densa cada una guarda pocos grupos que comparar
    Caja = tuple[float, float, float, float]
    cajas: dict[int, Caja] = {}  # grupo vivo → su caja
    cierre: dict[int, int] = {}  # grupo vivo → cuándo se cerró (el orden de salida)
    zonas: dict[int, tuple[int, int, int, int]] = {}  # grupo vivo → casillas en las que está anotado
    rejilla: dict[tuple[int, int], list[int]] = {}

    # Con números sueltos y no con `pymupdf.Rect` (crear uno es lento), con sus mismas reglas: una caja
    # vacía (una raya, de alto o ancho cero) no toca nada ni suma nada al unirla.
    def vacia(a: Caja) -> bool:
        return a[0] >= a[2] or a[1] >= a[3]

    def toca(g: Caja, r: Caja) -> bool:  # == (Rect(g) + (-0.5, -0.5, 0.5, 0.5)).intersects(r)
        g = (g[0] - 0.5, g[1] - 0.5, g[2] + 0.5, g[3] + 0.5)
        return not vacia(g) and not vacia(r) and g[0] < r[2] and r[0] < g[2] and g[1] < r[3] and r[1] < g[3]

    def unir(r: Caja, g: Caja) -> Caja:  # == Rect(r) | g
        if vacia(g):
            return r
        if vacia(r):
            return g
        # MuPDF une en precisión simple: se redondea igual para dar exactamente las mismas cajas.
        return struct.unpack("4f", struct.pack("4f", min(r[0], g[0]), min(r[1], g[1]), max(r[2], g[2]), max(r[3], g[3])))

    def casillas(r: Caja, margen: float = 0.0) -> tuple[int, int, int, int]:
        return (math.floor((r[0] - margen) / lado), math.floor((r[1] - margen) / lado),
                math.floor((r[2] + margen) / lado), math.floor((r[3] + margen) / lado))

    def anotar(g: int, nueva: tuple[int, int, int, int], vieja: tuple[int, int, int, int] | None) -> None:
        """Anota el grupo en las casillas de `nueva` que no estaban ya en `vieja` (incluida en ella)."""
        x0, y0, x1, y1 = nueva
        if vieja is None:
            franjas = [(x0, y0, x1, y1)]
        else:
            vx0, vy0, vx1, vy1 = vieja
            franjas = [(x0, y0, x1, vy0 - 1), (x0, vy1 + 1, x1, y1), (x0, vy0, vx0 - 1, vy1), (vx1 + 1, vy0, x1, vy1)]
        for a0, b0, a1, b1 in franjas:
            for cx in range(a0, a1 + 1):
                for cy in range(b0, b1 + 1):
                    rejilla.setdefault((cx, cy), []).append(g)

    for n, trazo in enumerate(trazos):
        r: Caja = (trazo.x0, trazo.y0, trazo.x1, trazo.y1)
        unidos: list[int] = []
        vistos: set[int] = set()
        while True:
            x0, y0, x1, y1 = casillas(r, margen=0.5)
            tocados: list[int] = []
            for cx in range(x0, x1 + 1):
                for cy in range(y0, y1 + 1):
                    lista = rejilla.get((cx, cy))
                    if not lista:
                        continue
                    vivos = [g for g in lista if g in cajas]
                    if len(vivos) != len(lista):
                        rejilla[(cx, cy)] = vivos  # los grupos ya absorbidos dejan de mirarse
                    for g in vivos:
                        if g not in vistos and toca(cajas[g], r):
                            vistos.add(g)
                            tocados.append(g)
            if not tocados:
                break
            for g in tocados:  # siguen vivos hasta el final: el que se quede conserva sus casillas
                r = unir(r, cajas[g])
                unidos.append(g)
        # El grupo resultante sigue con la anotación del mayor de los que absorbió: solo se añaden las
        # casillas nuevas (si no, un mapa que crece trazo a trazo se volvía a anotar entero cada vez).
        base = max(unidos, key=lambda g: _area_casillas(zonas[g]), default=None)
        nueva = casillas(r)
        if base is None:
            anotar(n, nueva, None)
            g_final = n
        else:
            vieja = zonas[base]
            nueva = (min(nueva[0], vieja[0]), min(nueva[1], vieja[1]), max(nueva[2], vieja[2]), max(nueva[3], vieja[3]))
            anotar(base, nueva, vieja)
            g_final = base
        for g in unidos:
            if g != g_final:
                del cajas[g], zonas[g], cierre[g]
        cajas[g_final], zonas[g_final], cierre[g_final] = r, nueva, n
    return [pymupdf.Rect(cajas[g]) for g in sorted(cajas, key=cierre.__getitem__)]


def _area_casillas(zona: tuple[int, int, int, int]) -> int:
    return (zona[2] - zona[0] + 1) * (zona[3] - zona[1] + 1)


def _hueco(linea: dict, icono: pymupdf.Rect) -> tuple[dict, list[int]] | None:
    """Fragmento de `linea` y posiciones de sus caracteres que quedan bajo el icono, si todos son espacios
    (el hueco que el original dejó para el icono)."""
    alto = linea["bbox"][3] - linea["bbox"][1]
    centro_y = (icono.y0 + icono.y1) / 2
    if not (linea["bbox"][1] - 3 < centro_y < linea["bbox"][3] + 3) or icono.height > alto * 2.2:
        return None
    debajo = []
    margen = icono.width * 0.2  # un icono puede tocar los paréntesis que lo rodean: «( ✋ )»
    for sp in linea["spans"]:
        for i, c in enumerate(sp["chars"]):
            x = (c["bbox"][0] + c["bbox"][2]) / 2
            if icono.x0 + margen <= x <= icono.x1 - margen:
                debajo.append((sp, i, c["c"]))
    if not debajo or any(ch.strip() for _sp, _i, ch in debajo) or len({id(sp) for sp, _i, _c in debajo}) != 1:
        return None
    return debajo[0][0], [i for _sp, i, _c in debajo]


def detectar(pagina: pymupdf.Page, ocupadas: list[pymupdf.Rect] | None = None) -> list[tuple[list[dict], list[tuple[pymupdf.Rect, int, dict, list[int]]]]]:
    """Párrafos con iconos en huecos de sus líneas: [(líneas, [(caja del icono, xref, fragmento, posiciones)])]."""
    ocupadas = ocupadas or []
    iconos = _iconos_de_pagina(pagina)
    if not iconos:
        return []
    salida = []
    for bloque in _lineas_con_texto(pagina):
        for lineas in layout._parrafos_del_bloque(bloque):
            caja = pymupdf.Rect(lineas[0]["bbox"])
            for ln in lineas[1:]:
                caja |= pymupdf.Rect(ln["bbox"])
            if any(caja.intersects(o) for o in ocupadas):
                continue
            hallados = []
            for r, xref in iconos:
                if any(r.intersects(h[0]) for h in hallados):
                    continue
                for ln in lineas:
                    hueco = _hueco(ln, r)
                    if hueco:
                        hallados.append((r, xref, *hueco))
                        break
            if hallados:
                salida.append((lineas, hallados))
    return salida


def _guardar_vectorial(doc: pymupdf.Document, n: int, caja: pymupdf.Rect, destino: Path) -> None:
    """PNG transparente de un icono de trazos: se dibuja la página solo con sus trazos (sin fondo, imágenes
    ni texto), recortada a la caja del icono."""
    with pymupdf.open() as solo:
        solo.insert_pdf(doc, from_page=n - 1, to_page=n - 1)
        pagina = solo[0]
        pagina.add_redact_annot(pagina.rect)
        # Sin fondo ni imágenes, pero con el texto: el número que lleva dentro («①») es parte del icono.
        pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                text=pymupdf.PDF_REDACT_TEXT_NONE)
        destino.parent.mkdir(parents=True, exist_ok=True)
        pagina.get_pixmap(matrix=pymupdf.Matrix(8, 8), clip=caja, alpha=True).save(destino)


def _guardar_png(doc: pymupdf.Document, xref: int, destino: Path) -> None:
    if destino.exists():
        return
    pix = pymupdf.Pixmap(doc, xref)
    smask = doc.extract_image(xref).get("smask", 0)
    if pix.colorspace is not None and pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    if smask:
        mascara = pymupdf.Pixmap(doc, smask)
        if (mascara.width, mascara.height) == (pix.width, pix.height):
            pix = pymupdf.Pixmap(pix, mascara)
    destino.parent.mkdir(parents=True, exist_ok=True)
    pix.save(destino)


def _zona_vectorial(pagina: pymupdf.Page, caja: pymupdf.Rect) -> pymupdf.Rect:
    """La caja del icono más la de los trazos pequeños que lo tocan (una sombra, un aro, un fondo), con
    holgura para el contorno: MuPDF solo borra un trazo si la zona cubre su caja más diez veces el grosor
    de la línea (el límite de inglete), así que con menos holgura el icono se quedaría en su sitio."""
    zona = pymupdf.Rect(caja) + (-0.5, -0.5, 0.5, 0.5)
    trazos = [(pymupdf.Rect(d["rect"]), d.get("width") or 0 if d.get("color") is not None else 0)
              for d in pagina.get_drawings() if d["rect"].width < LADO_MAXIMO and d["rect"].height < LADO_MAXIMO]
    holgura = 1.0
    crece = True
    while crece:
        crece = False
        for r, _grosor in trazos:
            if r.intersects(zona) and not zona.contains(r):
                zona |= r + (-0.5, -0.5, 0.5, 0.5)
                crece = True
    for r, grosor in trazos:
        if zona.contains(r):
            holgura = max(holgura, grosor * 10 + 0.5)
    return zona + (-holgura, -holgura, holgura, holgura)


def _nombres_en_copia(pagina: pymupdf.Page, cajas: list[pymupdf.Rect]) -> set[str]:
    """Nombres de recurso, en la copia que se prepara, de las imágenes que están en esas cajas. Se buscan
    por su sitio (la copia puede tener otra numeración interna). Un nombre solo se devuelve si todas sus
    apariciones en la página son de esas cajas: si no, quitarlo borraría también otra imagen."""
    nombres: dict[int, set[str]] = {}  # una misma imagen puede tener varios nombres en la página (uno por sitio)
    for im in pagina.get_images(full=True):
        if im[9] == 0:
            nombres.setdefault(im[0], set()).add(im[7])
    apariciones: dict[int, list[pymupdf.Rect]] = {}
    for info in pagina.get_image_info(xrefs=True):
        if info.get("xref") in nombres:
            apariciones.setdefault(info["xref"], []).append(pymupdf.Rect(info["bbox"]))

    def es_icono(r: pymupdf.Rect) -> bool:
        return any(abs(r.x0 - c.x0) < 1 and abs(r.y0 - c.y0) < 1 and abs(r.x1 - c.x1) < 1 and abs(r.y1 - c.y1) < 1 for c in cajas)

    return {n for x, rects in apariciones.items() if rects and all(es_icono(r) for r in rects) for n in nombres[x]}


def _quitar_iconos(doc: pymupdf.Document, pagina: pymupdf.Page, nombres: set[str]) -> None:
    """Quita de la página las imágenes con esos nombres de recurso (todas sus apariciones en ella), sin
    tocar el fondo. Por nombre: la copia que se prepara puede tener otra numeración interna que el original."""
    if not nombres:
        return
    pagina.clean_contents()
    for contenido in pagina.get_contents():
        flujo = doc.xref_stream(contenido)
        for nombre in nombres:
            flujo = re.sub(rb"/" + re.escape(nombre.encode()) + rb"\s+Do\b", b"", flujo)
        doc.update_stream(contenido, flujo)


def preparar(pdf: Path, original: Path, destino: Path, paginas: list[int], carpeta_iconos: Path,
             ocupadas: dict[int, list] | None = None) -> list[Parrafo]:
    """Copia de `pdf` sin los párrafos con iconos ni sus iconos (los compone PyLore). Los párrafos se
    buscan en `original`. Devuelve los apartados; si no hay ninguno, no se escribe `destino`."""
    parrafos: list[Parrafo] = []
    from .. import corrections

    with pymupdf.open(original) as orig, pymupdf.open(pdf) as doc:
        for n in paginas:
            if not 1 <= n <= min(orig.page_count, doc.page_count):
                continue
            pagina_o = orig[n - 1]
            hallados = detectar(pagina_o, [pymupdf.Rect(c) for c in (ocupadas or {}).get(n, [])])
            if not hallados:
                continue
            # Lo que otro paso ya apartó (una capital, una tabla, un mapa) ya no tiene texto en la copia.
            hallados = [(lns, ics) for lns, ics in hallados
                        if doc[n - 1].get_text("text", clip=pymupdf.Rect(lns[0]["bbox"])).strip()]
            # Un icono se puede quitar si todas sus apariciones en la página son iconos de texto. Las que un
            # paso anterior ya quitó de la copia (el mismo icono en una celda de una lista) no cuentan: ese
            # icono ya no está, y este párrafo tiene que componerlo.
            en_copia = [pymupdf.Rect(i["bbox"]) for i in doc[n - 1].get_image_info()]

            def presente(r: pymupdf.Rect, en_copia: list[pymupdf.Rect] = en_copia) -> bool:
                return any(abs(r.x0 - c.x0) < 1 and abs(r.y0 - c.y0) < 1 and abs(r.x1 - c.x1) < 1 and abs(r.y1 - c.y1) < 1
                           for c in en_copia)

            usos: dict[int, int] = {}
            for r, xref in _iconos_de_pagina(pagina_o):
                if presente(r):
                    usos[xref] = usos.get(xref, 0) + 1
            while True:  # quitar un párrafo puede dejar a otro con un icono compartido que ya no se puede quitar
                en_texto: dict[int, int] = {}
                for _l, ics in hallados:
                    for r, xref, _sp, _pos in ics:
                        if presente(r):
                            en_texto[xref] = en_texto.get(xref, 0) + 1
                validos = [(lns, ics) for lns, ics in hallados
                           if all(not x or not presente(r) or usos.get(x, 0) == en_texto.get(x, 0) for r, x, _s, _p in ics)]
                if len(validos) == len(hallados):
                    break
                hallados = validos
            if not hallados:
                continue
            quitar = []
            for k, (lineas, iconos) in enumerate(hallados):
                p = _parrafo(orig, n, k, lineas, iconos, carpeta_iconos, corrections)
                parrafos.append(p)
                quitar.extend(i.xref for i in p.iconos)
                pagina = doc[n - 1]
                for ln in lineas:
                    pagina.add_redact_annot(pymupdf.Rect(ln["bbox"]))
            pagina = doc[n - 1]
            pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            # Los de trazos: el grupo de trazos pequeños que forman el icono (el círculo y su sombra), y solo
            # lo que cae entero dentro (nunca un marco o un fondo); el texto de alrededor no se toca.
            vectoriales = [i for p in parrafos if p.pagina == n for i in p.iconos if not i.xref]
            for i in vectoriales:
                pagina.add_redact_annot(_zona_vectorial(pagina, pymupdf.Rect(i.caja)))
            if vectoriales:
                pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                        text=pymupdf.PDF_REDACT_TEXT_NONE)
            _quitar_iconos(doc, pagina, _nombres_en_copia(pagina, [pymupdf.Rect(i.caja) for p in parrafos
                                                                   if p.pagina == n for i in p.iconos if i.xref]))
        if parrafos:
            doc.save(destino, garbage=4, deflate=True)
            log.info("Párrafos con iconos dentro del texto: %d (PyLore los compone con el icono en su sitio).", len(parrafos))
    return parrafos


def _parrafo(doc: pymupdf.Document, n: int, k: int, lineas: list[dict], iconos: list, carpeta: Path, corrections) -> Parrafo:
    # La marca sustituye a los espacios del hueco, en el fragmento de la línea donde estaba.
    for numero, (_r, _x, sp, posiciones) in enumerate(sorted(iconos, key=lambda i: (i[0].y0, i[0].x0)), 1):
        texto = sp["text"]
        sp["text"] = f"{texto[:posiciones[0]].rstrip()} {marca(numero)} {texto[posiciones[-1] + 1:].lstrip()}"
    caja = pymupdf.Rect(lineas[0]["bbox"])
    for ln in lineas[1:]:
        caja |= pymupdf.Rect(ln["bbox"])
    spans = [sp for ln in lineas for sp in ln["spans"] if sp["text"].strip()]
    pesos: dict[str, int] = {}
    colores: dict[int, int] = {}
    for sp in spans:
        pesos[sp["font"]] = pesos.get(sp["font"], 0) + len(sp["text"].strip())
        colores[sp["color"]] = colores.get(sp["color"], 0) + len(sp["text"].strip())
    tamano = layout.tamano_dominante(spans)
    lista = []
    for numero, (r, xref, _sp, _pos) in enumerate(sorted(iconos, key=lambda i: (i[0].y0, i[0].x0)), 1):
        if xref:
            archivo = f"icono-{xref}.png"
            _guardar_png(doc, xref, carpeta / archivo)
        else:
            archivo = f"icono-p{n}-{round(r.x0)}-{round(r.y0)}.png"
            _guardar_vectorial(doc, n, r, carpeta / archivo)
        lista.append(Icono(numero, xref, tuple(round(v, 2) for v in r), archivo))
    return Parrafo(
        pagina=n, indice=k, caja=tuple(round(v, 2) for v in caja), original=layout.a_html(lineas),
        fuente=max(pesos, key=pesos.get).split("+")[-1] if pesos else "", tamano=tamano,
        color=max(colores, key=colores.get) if colores else 0, alineacion=corrections._alineacion(lineas, caja, tamano),
        iconos=lista,
    )


def guardar(parrafos: list[Parrafo], ruta: Path) -> None:
    ruta.write_text(json.dumps([asdict(p) for p in parrafos], ensure_ascii=False), encoding="utf-8")


def cargar(ruta: Path) -> list[Parrafo]:
    try:
        salida = []
        for d in json.loads(ruta.read_text(encoding="utf-8")):
            iconos = [Icono(**{**i, "caja": tuple(i["caja"])}) for i in d.pop("iconos")]
            salida.append(Parrafo(**{**d, "caja": tuple(d["caja"])}, iconos=iconos))
        return salida
    except (OSError, ValueError, TypeError, KeyError):
        return []


# ─── Traducción ───────────────────────────────────────────────────────────────────────────────────

def prompt_traduccion(parrafos: list[Parrafo], nombre_destino: str) -> str:
    entradas = [{"id": p.clave, "input": p.original} for p in parrafos]
    return (
        f"Translate each item's 'input' into {nombre_destino}, following all the rules above. Each item is a paragraph "
        "with small icons inside the text, written as markers like ⟦1⟧ or ⟦2⟧. Keep every marker exactly once, unchanged, "
        "placed where the icon belongs in the translated sentence (next to the same words as in the original), and keep "
        "the <i> and <b> tags around the same words. "
        'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def leer_traducciones(respuesta: str, parrafos: list[Parrafo]) -> dict[str, str]:
    validos = {p.clave for p in parrafos}
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return {}
    return {d["id"]: d["output"].strip() for d in (datos if isinstance(datos, list) else [])
            if isinstance(d, dict) and d.get("id") in validos and isinstance(d.get("output"), str)}


# ─── Después de traducir ──────────────────────────────────────────────────────────────────────────

def sin_marcas(texto: str) -> str:
    """El texto sin las marcas de los iconos (para elegir la fuente: «⟦» no es una letra del texto)."""
    return _RE_MARCA.sub("", texto)


def con_iconos(texto: str, p: Parrafo, tamano: float | None = None) -> tuple[str, list[Icono]]:
    """HTML con cada marca cambiada por su icono (a la altura de la letra). Devuelve también los iconos
    cuya marca se perdió (se vuelven a poner en su sitio original)."""
    return html_con_iconos(texto, p.iconos, tamano or p.tamano)


def html_con_iconos(texto: str, lista: list[Icono], tamano: float) -> tuple[str, list[Icono]]:
    """Como `con_iconos`, para cualquier texto con marcas (también una celda de una lista o una tabla)."""
    por_numero = {i.numero: i for i in lista}
    puestos: set[int] = set()

    def poner(m: re.Match) -> str:
        i = por_numero.get(int(m.group(1)))
        if i is None or i.numero in puestos:
            return ""
        puestos.add(i.numero)
        ancho, alto = i.caja[2] - i.caja[0], i.caja[3] - i.caja[1]
        if alto > tamano * ALTO_ICONO:  # como mucho, la altura de la línea: si no, la separa de las demás
            ancho, alto = ancho * tamano * ALTO_ICONO / alto, tamano * ALTO_ICONO
        return f'<img src="{html.escape(i.archivo)}" width="{ancho:.2f}" height="{alto:.2f}"/>'

    cuerpo = _RE_MARCA.sub(poner, texto)
    return re.sub(r"\s{2,}", " ", cuerpo).strip(), [i for i in lista if i.numero not in puestos]


def _archivo(carpetas: list[Path]) -> pymupdf.Archive:
    archivo = pymupdf.Archive()
    for c in carpetas:
        if c is not None and Path(c).is_dir():
            archivo.add(str(c))
    return archivo


def _cabe(html_texto: str, caja: pymupdf.Rect, carpetas: list[Path]) -> bool:
    escritor = pymupdf.DocumentWriter(io.BytesIO())
    dispositivo = escritor.begin_page(pymupdf.Rect(0, 0, 3000, 3000))
    historia = pymupdf.Story(html=html_texto, archive=_archivo(carpetas))
    mas, _ = historia.place(caja)
    historia.draw(dispositivo)
    escritor.end_page()
    escritor.close()
    return not mas


def _dibujar(pagina: pymupdf.Page, html_texto: str, caja: pymupdf.Rect, carpetas: list[Path]) -> None:
    memoria = io.BytesIO()
    escritor = pymupdf.DocumentWriter(memoria)
    dispositivo = escritor.begin_page(pagina.rect)
    historia = pymupdf.Story(html=html_texto, archive=_archivo(carpetas))
    historia.place(caja)
    historia.draw(dispositivo)
    escritor.end_page()
    escritor.close()
    with pymupdf.open("pdf", memoria.getvalue()) as temporal:
        pagina.show_pdf_page(pagina.rect, temporal, 0)


def restaurar(pdf_traducido: Path, por_indice: dict[int, list[Parrafo]], traducciones: dict[str, str], original: Path,
              carpeta_iconos: Path, carpeta_fuentes: Path, plan: dict | None = None) -> int:
    """Escribe cada párrafo traducido en su sitio, con sus iconos dentro de la línea. Sin traducción se
    escribe el original (nunca queda vacío). Devuelve cuántos párrafos se componen."""
    if not por_indice:
        return 0
    from . import fonts

    del_pdf: dict = {}
    sistema: dict = {}
    try:
        with pymupdf.open(original) as orig:
            del_pdf = fonts.extraer_del_pdf(orig, sorted({p.pagina for ps in por_indice.values() for p in ps}), carpeta_fuentes / "pdf")
        sistema = fonts.indice_sistema()
    except Exception:  # noqa: BLE001 - sin las fuentes del original se escribe en Noto
        log.exception("No se pudieron leer las fuentes del original para los párrafos con iconos.")
    hechos = 0
    with pymupdf.open(pdf_traducido) as doc:
        for indice, parrafos in por_indice.items():
            if indice >= doc.page_count:
                continue
            pagina = doc[indice]
            for p in parrafos:
                texto = traducciones.get(p.clave) or p.original
                try:
                    hechos += _componer(pagina, p, texto, carpeta_iconos, carpeta_fuentes, del_pdf, sistema, plan, fonts)
                except Exception:  # noqa: BLE001 - un párrafo que falla no debe tumbar la página
                    # Casi siempre es su letra (en Windows hay fuentes que MuPDF no sabe escribir en un
                    # PDF): se compone con la de reserva para que el párrafo no quede en blanco.
                    log.exception("No se pudo componer el párrafo con iconos %s con su letra; se usa la de reserva.", p.clave)
                    try:
                        hechos += _componer(pagina, p, texto, carpeta_iconos, carpeta_fuentes, del_pdf, sistema, plan, fonts,
                                            con_su_letra=False)
                    except Exception:  # noqa: BLE001
                        log.exception("No se pudo componer el párrafo con iconos %s.", p.clave)
        if hechos:
            temporal = pdf_traducido.with_name(pdf_traducido.name + ".icons.tmp")
            doc.save(temporal, garbage=4, deflate=True)
    if hechos:
        temporal.replace(pdf_traducido)
    return hechos


def _componer(pagina: pymupdf.Page, p: Parrafo, texto: str, carpeta_iconos: Path, carpeta_fuentes: Path,
              del_pdf: dict, sistema: dict, plan: dict | None, fonts, con_su_letra: bool = True) -> int:
    perdidos = con_iconos(texto, p)[1]
    plano = html.unescape(re.sub(r"<[^>]+>", "", _RE_MARCA.sub("", texto)))
    familia = (fonts.de_plan(plan, p.fuente, plano, fonts._estilos_html(texto), del_pdf, sistema)
               if p.fuente and con_su_letra else None)
    if familia is not None:
        carpeta_letra, reglas = carpeta_fuentes, fonts.css(familia, carpeta_fuentes)
    else:
        sans = any(s in p.fuente.lower() for s in ("sans", "myriad", "arial", "helvet", "gothic"))
        carpeta_letra, reglas = layout._fuentes_noto("Sans" if sans else "Serif")
    carpetas = [carpeta_iconos, carpeta_letra]
    caja = pymupdf.Rect(p.caja)
    otras = [pymupdf.Rect(ln["bbox"]) for b in layout._lineas(pagina) for ln in b
             if not caja.intersects(pymupdf.Rect(ln["bbox"]))]
    otras += [pymupdf.Rect(im["bbox"]) for im in pagina.get_image_info() if not pymupdf.Rect(im["bbox"]).contains(caja)]
    abajo = layout._hueco_debajo(pagina, caja, otras)
    destino = pymupdf.Rect(caja.x0, caja.y0, caja.x1 + 1, max(caja.y1 + 1, min(abajo, caja.y1 + max(p.tamano * 3, caja.height * 0.6))))
    t = p.tamano
    def html_a(tamano: float) -> str:
        return layout.html_parrafo(con_iconos(texto, p, tamano)[0], tamano, p.color, reglas, p.alineacion)

    while t > p.tamano * REDUCCION_MAXIMA and not _cabe(html_a(t), destino, carpetas):
        t -= 0.25
    _dibujar(pagina, html_a(t), destino, carpetas)
    for i in perdidos:  # sin su marca: en su sitio, como estaba
        pagina.insert_image(pymupdf.Rect(i.caja), filename=str(carpeta_iconos / i.archivo), overlay=True)
    if perdidos:
        log.warning("Párrafo %s: %d icono(s) sin marca en la traducción; se dejan en su sitio original.", p.clave, len(perdidos))
    return 1
