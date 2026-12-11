"""Libro electrónico (EPUB 3) a partir del PDF traducido, para leerlo en el móvil o en un lector.

El PDF conserva la maquetación; el EPUB, en cambio, es texto que se adapta a la pantalla. Se hace en
local con PyMuPDF y la biblioteca estándar (sin gastar cuota):

- **Portada**: la primera página, como imagen (la ven las bibliotecas de los lectores).
- **Orden de lectura** por columnas: lo que ocupa todo el ancho corta la página en franjas y, dentro
  de cada franja, se lee la columna izquierda y luego la derecha.
- **Ilustraciones** en su sitio. Se descartan los adornos que se repiten en muchas páginas, las
  imágenes diminutas y los fondos que hay debajo del texto.
- **Títulos** (letra claramente mayor que la del texto) en tres niveles; forman el índice y cada
  título principal abre un capítulo (un archivo).
- **Tablas** de verdad (`<table>`), con las mismas celdas que PyLore detecta y traduce en el PDF.
- Se quitan las cabeceras y pies repetidos y los puntos guía de los índices; se unen las palabras
  partidas y los párrafos que siguen en la columna o la página siguiente; la capital decorativa
  vuelve a su párrafo. Las cursivas y negritas se mantienen.
- Los números de página del PDF quedan como marcas invisibles («page-list»): el lector puede
  saltar a «la página 30 del manual».
"""

from __future__ import annotations

import hashlib
import html
import re
import statistics
import uuid
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

MARGEN_CABECERA = 0.07  # franja superior e inferior (proporción de la página) donde viven cabeceras y pies
AREA_MINIMA_IMAGEN = 0.012  # proporción de la página: por debajo, viñetas y adornos
LADO_MINIMO_IMAGEN = 36  # puntos
ANCHO_MAXIMO_IMAGEN = 1400  # píxeles: las más grandes se reducen (el EPUB no necesita calidad de imprenta)
_RE_NUMEROS = re.compile(r"\d+")
_RE_PRIVADO = re.compile("[-]")  # glifos decorativos de uso privado (sin significado como texto)
_RE_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_RE_PALABRA = re.compile(r"[^\W\d_]+")
_RE_GUIA = re.compile(r"\s*(?:\.\s*){4,}\s*\d{0,4}\s*$")  # «Capítulo uno ........ 3» → «Capítulo uno»
_RE_GUIA_DENTRO = re.compile(r"\s*(?:\.\s*){4,}\s*\d{1,4}\s+(?=\S)")  # dos entradas del índice en una línea
_RE_NUMERO_PEGADO = re.compile(r"(?<=[^\W\d])(?:</[ib]>)?\s?\.\s?\d{1,3}$")  # «Las tierras de Nehwon.4»


def quitar_guias(contenido: str) -> str:
    """Entradas de índice: sin puntos guía ni número de página (en un libro electrónico no sirven) y,
    si dos entradas iban en la misma línea, una debajo de otra."""
    plano = _plano(contenido)
    if not (_RE_GUIA.search(plano) or _RE_GUIA_DENTRO.search(plano) or (len(plano) < 90 and _RE_NUMERO_PEGADO.search(contenido))):
        return contenido
    contenido = _RE_GUIA_DENTRO.sub("<br/>", contenido)
    contenido = _RE_GUIA.sub("", contenido)
    if len(plano) < 90:
        contenido = re.sub(r"\s?\.\s?\d{1,3}((?:</[ib]>)?)$", r"\1", contenido) if _RE_NUMERO_PEGADO.search(contenido) else contenido
    return contenido.strip()
_FIN_DE_FRASE = (".", "!", "?", ":", "»", "”", '"', ")", "…")


@dataclass
class Elemento:
    """Algo que va en el libro, con su posición en la página para ordenarlo."""

    tipo: str  # «texto», «imagen», «tabla»
    caja: tuple[float, float, float, float]
    lineas: list = field(default_factory=list)  # texto: líneas (listas de spans)
    texto: str = ""
    tamano: float = 0.0
    borde: bool = False  # en la franja de cabeceras y pies
    imagen: str = ""  # imagen: huella (para el archivo y para quitar los adornos repetidos)
    xref: int = 0
    filas: list = field(default_factory=list)  # tabla: filas de celdas (HTML)


# ─── Lectura de cada página ───────────────────────────────────────────────────────────────────
def _clave_repetida(texto: str) -> str:
    return _RE_NUMEROS.sub("#", texto.strip().lower())


def _texto_spans(lineas: list[list[dict]]) -> str:
    return " ".join("".join(s["text"] for s in ln) for ln in lineas).strip()


def _lineas(bloque: dict) -> list[list[dict]]:
    salida = []
    for ln in bloque.get("lines", []):
        spans = [s for s in ln["spans"] if s["text"].strip()]
        if spans:
            salida.append(spans)
    return salida


def _tamano(spans: list[dict]) -> float:
    return statistics.median(s["size"] for s in spans)


def _es_capital(ln: list[dict], resto: list[dict]) -> bool:
    letra = ln[0]["text"].strip()
    return len(letra) == 1 and letra.isalpha() and bool(resto) and ln[0]["size"] >= _tamano(resto) * 1.8


def _trozos(lineas: list[list[dict]]) -> list[list[list[dict]]]:
    """Parte un bloque donde cambia mucho el tamaño de letra (un título pegado a su párrafo) y separa
    la capital decorativa (una letra sola, mucho mayor que el resto de su línea)."""
    trozos: list[list[list[dict]]] = []
    tras_capital = False
    for ln in lineas:
        if len(ln) > 1 and _es_capital(ln, ln[1:]):
            trozos.append([[ln[0]]])
            ln, tras_capital = ln[1:], True
        if trozos and not tras_capital and 0.77 <= _tamano(ln) / _tamano([s for x in trozos[-1] for s in x]) <= 1.3:
            trozos[-1].append(ln)
        else:
            trozos.append([ln])
        tras_capital = False
    return trozos


def _celdas_html(lineas_pagina: list[list[dict]], tabla, voc: set[str], alto: float = 0.0) -> list[list[str]]:
    """Filas de la tabla con el texto traducido de cada celda (varios elementos, uno por línea). Cada
    línea de la página va a UNA celda: de las que contienen su centro, la que empieza más cerca de ella
    (una celda que ocupa varias columnas no se repite en la de al lado)."""
    celdas = sorted(tabla.celdas, key=lambda c: (c.fila, c.columna, c.elemento))
    asignadas: dict[int, list[list[dict]]] = {}
    for ln in lineas_pagina:
        x0l, y0l, y1l = ln[0]["bbox"][0], ln[0]["bbox"][1], ln[0]["bbox"][3]
        if alto and (y1l < alto * MARGEN_CABECERA or y0l > alto * (1 - MARGEN_CABECERA)):
            continue  # cabecera o pie de página dentro del recuadro de la tabla
        cx, cy = (x0l + ln[-1]["bbox"][2]) / 2, (y0l + y1l) / 2
        dentro = [k for k, c in enumerate(celdas) if c.caja[0] - 2 <= cx <= c.caja[2] + 2 and c.caja[1] - 2 <= cy <= c.caja[3] + 2]
        if dentro:
            mejor = min(dentro, key=lambda k: abs(celdas[k].caja[0] - x0l))
            asignadas.setdefault(mejor, []).append(ln)
    por_fila: dict[int, dict[int, list[str]]] = {}
    for k, c in enumerate(celdas):
        contenido = _a_html(asignadas[k], voc) if k in asignadas else ""
        if contenido:
            por_fila.setdefault(c.fila, {}).setdefault(c.columna, []).append(contenido)
    if not por_fila or not celdas:
        return []
    columnas = max(c.columna for c in celdas) + 1
    filas = [["<br/>".join(por_fila[f].get(k, [])) for k in range(columnas)] for f in sorted(por_fila)]
    return [f for f in filas if any(_plano(x) for x in f)]


def _anadir_texto(elementos: list[Elemento], lineas: list[list[dict]], zonas_tabla: list, alto: float) -> None:
    import pymupdf

    caja = pymupdf.Rect()
    for ln in lineas:
        for sp in ln:
            caja |= pymupdf.Rect(sp["bbox"])
    centro = pymupdf.Point((caja.x0 + caja.x1) / 2, (caja.y0 + caja.y1) / 2)
    if any(z.contains(centro) for z in zonas_tabla):
        return
    texto = _texto_spans(lineas)
    if len(texto) <= 1 and not texto.isalnum():
        return  # guiones sueltos añadidos al reparar palabras partidas, viñetas…
    elementos.append(Elemento("texto", tuple(caja), lineas=lineas, texto=texto, tamano=_tamano([s for ln in lineas for s in ln]),
                              borde=caja.y1 < alto * MARGEN_CABECERA or caja.y0 > alto * (1 - MARGEN_CABECERA)))


def _leer_pagina(doc, n: int, original, voc: set[str]) -> list[Elemento]:
    """Texto, imágenes y tablas de la página `n` (base 1) del PDF traducido."""
    import pymupdf

    pagina = doc[n - 1]
    ancho, alto = pagina.rect.width, pagina.rect.height
    elementos: list[Elemento] = []
    bloques = pagina.get_text("dict", flags=pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]

    # Tablas: se detectan en el original (donde la estructura está intacta) y se lee el texto
    # traducido que PyLore escribió en cada celda.
    zonas_tabla: list = []
    if original is not None and n <= original.page_count:
        from .engine import tables

        try:
            halladas, _ = tables.tablas_de_pagina(original[n - 1], n)
        except Exception:  # noqa: BLE001 - sin tablas, el texto sale como párrafos
            halladas = []
        for t in halladas:
            if t.tipo != "tabla":
                continue
            filas = _celdas_html([ln for b in bloques if b.get("type") == 0 for ln in _lineas(b)], t, voc, alto)
            if len(filas) >= 2:
                elementos.append(Elemento("tabla", tuple(t.caja), filas=filas))
                zonas_tabla.append(pymupdf.Rect(t.caja))

    for b in bloques:
        if b.get("type") != 0 or not _lineas(b):
            continue
        for lineas in _trozos(_lineas(b)):
            _anadir_texto(elementos, lineas, zonas_tabla, alto)

    textos = [pymupdf.Rect(e.caja) for e in elementos if e.tipo == "texto"]
    for info in pagina.get_image_info(hashes=True, xrefs=True):
        r = pymupdf.Rect(info["bbox"]) & pagina.rect
        if r.is_empty or not info.get("xref"):
            continue
        if r.width < LADO_MINIMO_IMAGEN or r.height < LADO_MINIMO_IMAGEN or r.width * r.height < ancho * alto * AREA_MINIMA_IMAGEN:
            continue
        # Fondo: casi toda la página, o con buena parte de texto encima (pergaminos, marcos).
        tapado = sum((t & r).width * (t & r).height for t in textos if t.intersects(r))
        if r.width * r.height > ancho * alto * 0.85 or tapado > r.width * r.height * 0.25:
            continue
        huella = hashlib.sha1(info.get("digest") or str(info["xref"]).encode()).hexdigest()[:16]
        elementos.append(Elemento("imagen", tuple(r), imagen=huella, xref=info["xref"]))
    return elementos


# ─── Orden de lectura ─────────────────────────────────────────────────────────────────────────
def ordenar(elementos: list[Elemento], ancho: float) -> list[Elemento]:
    """Orden de lectura: lo que ocupa más de media página de ancho (o cruza el centro) va en su sitio
    y separa franjas; dentro de cada franja, primero la columna izquierda y luego la derecha."""
    centro = ancho / 2
    ordenados = sorted(elementos, key=lambda e: (e.caja[1], e.caja[0]))
    salida: list[Elemento] = []
    franja: list[Elemento] = []

    def vaciar() -> None:
        izquierda = [e for e in franja if (e.caja[0] + e.caja[2]) / 2 < centro]
        derecha = [e for e in franja if (e.caja[0] + e.caja[2]) / 2 >= centro]
        salida.extend(sorted(izquierda, key=lambda e: e.caja[1]) + sorted(derecha, key=lambda e: e.caja[1]))
        franja.clear()

    for e in ordenados:
        a_lo_ancho = e.caja[2] - e.caja[0] > ancho * 0.55 or (e.caja[0] < centro - 30 and e.caja[2] > centro + 30)
        if a_lo_ancho:
            vaciar()
            salida.append(e)
        else:
            franja.append(e)
    vaciar()
    return salida


# ─── Texto → HTML ─────────────────────────────────────────────────────────────────────────────
def _vocabulario(doc, numeros: list[int]) -> set[str]:
    """Palabras que aparecen enteras en mitad de una línea: sirven para saber si dos trozos partidos
    al final de una línea («s» / «angre») son una sola palabra («sangre»)."""
    voc: set[str] = set()
    for n in numeros:
        for linea in doc[n - 1].get_text("text").splitlines():
            voc.update(w.lower() for w in _RE_PALABRA.findall(linea)[1:-1])
    return voc


def niveles_de_titulo(tamanos: list[float]) -> dict[float, int]:
    """Nivel (1 a 3) de cada tamaño de título: los tamaños parecidos (a menos de un 12 %) van juntos."""
    grupos: list[list[float]] = []
    for t in sorted(set(tamanos), reverse=True):
        if grupos and t >= grupos[-1][-1] * 0.88:
            grupos[-1].append(t)
        else:
            grupos.append([t])
    return {t: min(3, i + 1) for i, g in enumerate(grupos) for t in g}


def _limpio(texto: str) -> str:
    return html.escape(_RE_CONTROL.sub("", _RE_PRIVADO.sub("", texto)))


def _a_html(lineas: list[list[dict]], voc: set[str]) -> str:
    partes: list[str] = []
    for i, ln in enumerate(lineas):
        for k, s in enumerate(ln):
            t = _limpio(s["text"])
            if k and s["bbox"][0] - ln[k - 1]["bbox"][2] > s["size"] * 0.25 and not (ln[k - 1]["text"][-1:].isspace() or s["text"][:1].isspace()):
                partes.append(" ")  # otra celda u otra columna en la misma línea
            nombre = s.get("font", "").lower()
            if s["flags"] & 2 or "italic" in nombre:
                t = f"<i>{t}</i>"
            if s["flags"] & 16 or "bold" in nombre:
                t = f"<b>{t}</b>"
            partes.append(t)
        if i + 1 < len(lineas):
            fin = "".join(s["text"] for s in ln)
            sigue = "".join(s["text"] for s in lineas[i + 1]).lstrip()
            a = _RE_PALABRA.findall(fin.rstrip("-­"))
            b = _RE_PALABRA.findall(sigue)
            partida = (a and b and not fin[-1:].isspace() and sigue[:1].islower()
                       and (fin.rstrip().endswith(("-", "­")) or (a[-1] + b[0]).lower() in voc))
            if partida and fin.rstrip().endswith(("-", "­")):
                partes[-1] = re.sub(r"[-­](</[ib]>)?$", r"\1", partes[-1])
            partes.append("" if partida else " ")
    texto = "".join(partes)
    for _ in range(2):
        texto = texto.replace("</i><i>", "").replace("</b><b>", "").replace("</i> <i>", " ").replace("</b> <b>", " ")
    return re.sub(r"\s+", " ", texto).strip()


def _plano(contenido: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", contenido)).strip()


def _sigue(anterior: str, siguiente: str) -> bool:
    """¿`siguiente` continúa el párrafo `anterior` (cortado por el cambio de columna o de página)?"""
    a, s = _plano(anterior), _plano(siguiente)
    return bool(a and s) and not a.endswith(_FIN_DE_FRASE) and (s[:1].islower() or s[:1].isdigit() or a.endswith((",", ";", "-", "—")))


# ─── Libro ────────────────────────────────────────────────────────────────────────────────────
@dataclass
class _Capitulo:
    archivo: str
    titulo: str = ""
    cuerpo: list[str] = field(default_factory=list)


def _imagen_bytes(doc, xref: int) -> tuple[bytes, str] | None:
    """JPEG o PNG de la imagen (con su transparencia, en RGB y como mucho ANCHO_MAXIMO_IMAGEN)."""
    import pymupdf

    try:
        info = doc.extract_image(xref)
        if info.get("ext") in ("jpeg", "jpg") and not info.get("smask") and info.get("colorspace") in (1, 3) \
                and info.get("width", 0) <= ANCHO_MAXIMO_IMAGEN:
            return info["image"], "jpg"
        pix = pymupdf.Pixmap(doc, xref)
        if info.get("smask"):
            try:
                pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, info["smask"]))
            except Exception:  # noqa: BLE001 - máscara rara: sin transparencia
                pass
        if pix.colorspace and pix.colorspace.n > 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        while pix.width > ANCHO_MAXIMO_IMAGEN:
            pix.shrink(1)
        if pix.alpha:
            return pix.tobytes("png"), "png"
        return pix.tobytes("jpeg", jpg_quality=85), "jpg"
    except Exception:  # noqa: BLE001 - una imagen ilegible no impide el libro
        return None


@dataclass
class Libro:
    """Contenido del libro ya ordenado y en HTML: lo escriben `crear_epub` y `crear_markdown`."""

    capitulos: list[_Capitulo]
    indice: list[tuple[int, str, str]]  # (nivel, título, destino «capNNN.xhtml#ancla»)
    imagenes: dict[str, tuple[str, bytes]]  # huella → (archivo «img/…», datos)
    lista_paginas: list[tuple[int, str]]  # (número de página del PDF, destino)
    portada: bytes | None


def crear_epub(pdf: Path, destino: Path, titulo: str, idioma: str = "es", original: Path | None = None,
               paginas: list[int] | None = None) -> Path:
    """Escribe `destino` (.epub) con el contenido del PDF traducido y lo devuelve.

    `original`: el PDF sin traducir (para reconocer las tablas). `paginas`: las páginas traducidas
    (base 1); por defecto, todas."""
    libro = leer_libro(pdf, original, paginas)
    _escribir(destino, titulo, idioma, pdf, libro.capitulos, libro.indice, libro.imagenes, libro.lista_paginas, libro.portada)
    return destino


def leer_libro(pdf: Path, original: Path | None = None, paginas: list[int] | None = None) -> Libro:
    """Lee el PDF traducido y lo convierte en capítulos HTML (ver la documentación del módulo)."""
    import pymupdf

    doc = pymupdf.open(pdf)
    orig = pymupdf.open(original) if original and Path(original).is_file() else None
    try:
        numeros = [p for p in (paginas or range(1, doc.page_count + 1)) if 1 <= p <= doc.page_count]
        voc = _vocabulario(doc, numeros)
        leidas = {n: _leer_pagina(doc, n, orig, voc) for n in numeros}
        ancho = doc[numeros[0] - 1].rect.width if numeros else 612

        # Cabeceras y pies repetidos (con el número de página cambiado) en al menos un tercio de las páginas.
        veces = Counter(_clave_repetida(e.texto) for es in leidas.values() for e in es if e.tipo == "texto" and e.borde)
        repetidos = {k for k, v in veces.items() if v >= max(3, len(numeros) / 3)}
        # Adornos: la misma imagen en muchas páginas.
        en_paginas = Counter(e.imagen for es in leidas.values() for e in {x.imagen: x for x in es if x.tipo == "imagen"}.values())
        adornos = {k for k, v in en_paginas.items() if v >= max(3, len(numeros) / 4)}

        cuerpo_tam = [e.tamano for es in leidas.values() for e in es if e.tipo == "texto" and len(e.texto) > 80]
        normal = statistics.median(cuerpo_tam) if cuerpo_tam else 10.0
        niveles = niveles_de_titulo([round(e.tamano * 2) / 2 for es in leidas.values() for e in es
                                     if e.tipo == "texto" and e.tamano >= normal * 1.3 and 1 < len(e.texto.strip()) < 120
                                     and _clave_repetida(e.texto) not in repetidos])

        def nivel(tamano: float) -> int:
            return niveles.get(round(tamano * 2) / 2, 3)

        capitulos: list[_Capitulo] = [_Capitulo("cap001.xhtml")]
        indice: list[tuple[int, str, str]] = []  # (nivel, título, destino)
        imagenes: dict[str, tuple[str, bytes]] = {}  # huella → (archivo, datos)
        lista_paginas: list[tuple[int, str]] = []
        parrafo_abierto = False  # el último elemento del capítulo es un <p> que puede continuar
        capital = ""
        id_titulo = 0

        for n in numeros:
            marca = f"pag{n}"
            capitulos[-1].cuerpo.append(f'<span epub:type="pagebreak" role="doc-pagebreak" id="{marca}" title="{n}"></span>')
            lista_paginas.append((n, f"{capitulos[-1].archivo}#{marca}"))
            for e in ordenar(leidas[n], ancho):
                if e.tipo == "imagen":
                    if e.imagen in adornos:
                        continue
                    if e.imagen not in imagenes:
                        datos = _imagen_bytes(doc, e.xref)
                        if datos is None:
                            continue
                        imagenes[e.imagen] = (f"img/{e.imagen}.{datos[1]}", datos[0])
                    capitulos[-1].cuerpo.append(f'<figure><img src="{imagenes[e.imagen][0]}" alt=""/></figure>')
                    continue  # una ilustración no corta el párrafo que sigue en la otra columna
                if e.tipo == "tabla":
                    capitulos[-1].cuerpo.append(_tabla_html(e.filas))
                    parrafo_abierto = False
                    continue
                if e.borde and _clave_repetida(e.texto) in repetidos:
                    continue
                contenido = _a_html(e.lineas, voc)
                contenido = quitar_guias(contenido)
                if not contenido:
                    continue
                plano = _plano(contenido)
                if len(plano) == 1 and plano.isalpha() and e.tamano >= normal * 1.8:
                    capital = plano  # capital decorativa: vuelve a su párrafo
                    continue
                if e.tamano >= normal * 1.3 and len(e.texto) < 120 and not capital:
                    nv = nivel(e.tamano)
                    if nv == 1 and capitulos[-1].cuerpo and any(not x.startswith("<span") for x in capitulos[-1].cuerpo):
                        capitulos.append(_Capitulo(f"cap{len(capitulos) + 1:03d}.xhtml"))
                    id_titulo += 1
                    ancla = f"t{id_titulo}"
                    if re.fullmatch(r"<b>(?:(?!</?b>).)*</b>", contenido):
                        contenido = contenido[3:-4]  # el título ya va en negrita
                    capitulos[-1].cuerpo.append(f'<h{nv} id="{ancla}">{contenido}</h{nv}>')
                    capitulos[-1].titulo = capitulos[-1].titulo or plano
                    indice.append((nv, plano, f"{capitulos[-1].archivo}#{ancla}"))
                    parrafo_abierto = False
                    continue
                if capital:
                    contenido = f'<span class="capital">{html.escape(capital)}</span>{contenido}'
                    capital = ""
                ultimo = capitulos[-1].cuerpo[-1] if capitulos[-1].cuerpo else ""
                if parrafo_abierto and ultimo.startswith("<p>") and _sigue(ultimo[3:-4], contenido):
                    capitulos[-1].cuerpo[-1] = f"<p>{ultimo[3:-4]} {contenido}</p>"
                    continue
                if parrafo_abierto and capitulos[-1].cuerpo and capitulos[-1].cuerpo[-1].startswith("<span") \
                        and len(capitulos[-1].cuerpo) >= 2 and capitulos[-1].cuerpo[-2].startswith("<p>") \
                        and _sigue(capitulos[-1].cuerpo[-2][3:-4], contenido):
                    # El párrafo sigue en la página siguiente: se une y la marca de página queda dentro.
                    previo = capitulos[-1].cuerpo.pop(-2)
                    salto = capitulos[-1].cuerpo.pop()
                    capitulos[-1].cuerpo.append(f"<p>{previo[3:-4]} {salto}{contenido}</p>")
                    continue
                capitulos[-1].cuerpo.append(f"<p>{contenido}</p>")
                parrafo_abierto = True

        portada = None
        if numeros:
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(1.6, 1.6), alpha=False)  # la cubierta, aunque no se haya traducido
            portada = pix.tobytes("jpeg", jpg_quality=82)
        return Libro(capitulos, indice, imagenes, lista_paginas, portada)
    finally:
        doc.close()
        if orig is not None:
            orig.close()


def _tabla_html(filas: list[list[str]]) -> str:
    cabecera = filas[0] if all(c.startswith("<b>") and c.endswith("</b>") or not c for c in filas[0]) else None
    partes = ["<table>"]
    if cabecera:
        partes.append("<thead><tr>" + "".join(f"<th>{c[3:-4] if c else ''}</th>" for c in cabecera) + "</tr></thead>")
        filas = filas[1:]
    partes.append("<tbody>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in f) + "</tr>" for f in filas) + "</tbody></table>")
    return "".join(partes)


# ─── Escritura del archivo ────────────────────────────────────────────────────────────────────
CSS = """
body { font-family: serif; line-height: 1.5; margin: 0 4%; }
h1, h2, h3 { font-family: serif; line-height: 1.25; page-break-after: avoid; break-after: avoid; }
h1 { font-size: 1.6em; text-align: center; margin: 1.6em 0 1em; }
h2 { font-size: 1.3em; margin: 1.4em 0 .6em; }
h3 { font-size: 1.1em; margin: 1.2em 0 .4em; }
p { margin: 0 0 .65em; text-align: justify; hyphens: auto; -webkit-hyphens: auto; }
.capital { float: left; font-size: 3.1em; line-height: .9; margin: .05em .08em 0 0; font-weight: bold; }
figure { margin: 1em 0; text-align: center; page-break-inside: avoid; break-inside: avoid; }
figure img { max-width: 100%; height: auto; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: .9em; }
th, td { border-bottom: 1px solid #aaa; padding: .3em .45em; text-align: left; vertical-align: top; }
th { border-bottom: 2px solid #555; }
.portada { margin: 0; padding: 0; text-align: center; }
.portada img { max-width: 100%; max-height: 100%; }
""".strip()


def _xhtml(titulo: str, idioma: str, cuerpo: str, cabeza: str = "") -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="{idioma}" xml:lang="{idioma}">'
            f'<head><meta charset="UTF-8"/><title>{titulo}</title><link rel="stylesheet" type="text/css" href="estilo.css"/>{cabeza}</head>'
            f"<body>{cuerpo}</body></html>")


def _indice_anidado(indice: list[tuple[int, str, str]]) -> str:
    """<ol> anidados a partir de (nivel, título, destino); un salto de nivel de más se aplana."""
    salida, abiertos = [], 0
    for nivel, titulo, destino in indice:
        nivel = max(1, min(nivel, abiertos + 1)) if abiertos else 1
        if nivel > abiertos:
            salida.append("<ol>")
            abiertos += 1
        else:
            salida.append("</li>")
            while abiertos > nivel:
                salida.append("</ol></li>")
                abiertos -= 1
        salida.append(f'<li><a href="{destino}">{html.escape(titulo)}</a>')
    while abiertos:
        salida.append("</li></ol>")
        abiertos -= 1
    return "".join(salida)


def _escribir(destino: Path, titulo: str, idioma: str, pdf: Path, capitulos: list[_Capitulo],
              indice: list[tuple[int, str, str]], imagenes: dict[str, tuple[str, bytes]],
              lista_paginas: list[tuple[int, str]], portada: bytes | None) -> None:
    ident = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, str(pdf.resolve()))}"
    t = html.escape(titulo)
    capitulos = [c for c in capitulos if c.cuerpo]
    if not capitulos:
        capitulos = [_Capitulo("cap001.xhtml", cuerpo=[f"<p>{t}</p>"])]
    if not indice:
        indice = [(1, titulo, capitulos[0].archivo)]
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    zd = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(temporal, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/libro.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
                   compress_type=zd)
        z.writestr("OEBPS/estilo.css", CSS, compress_type=zd)
        manifiesto = ['<item id="nav" href="indice.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                      '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                      '<item id="css" href="estilo.css" media-type="text/css"/>']
        orden = []
        if portada:
            z.writestr("OEBPS/img/portada.jpg", portada, compress_type=zipfile.ZIP_STORED)
            z.writestr("OEBPS/portada.xhtml", _xhtml(t, idioma, f'<div class="portada"><img src="img/portada.jpg" alt="{t}"/></div>'),
                       compress_type=zd)
            manifiesto += ['<item id="portada-img" href="img/portada.jpg" media-type="image/jpeg" properties="cover-image"/>',
                           '<item id="portada" href="portada.xhtml" media-type="application/xhtml+xml"/>']
            orden.append('<itemref idref="portada" linear="yes"/>')
        for i, (archivo, datos) in enumerate(imagenes.values()):
            z.writestr(f"OEBPS/{archivo}", datos, compress_type=zipfile.ZIP_STORED)
            tipo = "image/png" if archivo.endswith(".png") else "image/jpeg"
            manifiesto.append(f'<item id="i{i}" href="{archivo}" media-type="{tipo}"/>')
        for i, c in enumerate(capitulos):
            z.writestr(f"OEBPS/{c.archivo}", _xhtml(html.escape(c.titulo) or t, idioma, "\n".join(c.cuerpo)), compress_type=zd)
            manifiesto.append(f'<item id="c{i}" href="{c.archivo}" media-type="application/xhtml+xml"/>')
            orden.append(f'<itemref idref="c{i}"/>')
        paginas_nav = "".join(f'<li><a href="{d}">{n}</a></li>' for n, d in lista_paginas)
        primero = capitulos[0].archivo
        z.writestr("OEBPS/indice.xhtml", _xhtml(t, idioma,
            f'<nav epub:type="toc" id="toc"><h1>{t}</h1>{_indice_anidado(indice)}</nav>'
            + (f'<nav epub:type="page-list" id="paginas" hidden=""><ol>{paginas_nav}</ol></nav>' if paginas_nav else "")
            + '<nav epub:type="landmarks" id="landmarks" hidden=""><ol>'
            + ('<li><a epub:type="cover" href="portada.xhtml">Cover</a></li>' if portada else "")
            + f'<li><a epub:type="toc" href="indice.xhtml">Contents</a></li><li><a epub:type="bodymatter" href="{primero}">Start</a></li></ol></nav>'),
            compress_type=zd)
        puntos = "".join(f'<navPoint id="np{i}" playOrder="{i + 1}"><navLabel><text>{html.escape(ti)}</text></navLabel><content src="{d}"/></navPoint>'
                         for i, (_nv, ti, d) in enumerate(indice))
        z.writestr("OEBPS/toc.ncx",
                   '<?xml version="1.0" encoding="UTF-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                   f'<head><meta name="dtb:uid" content="{ident}"/></head><docTitle><text>{t}</text></docTitle>'
                   f"<navMap>{puntos}</navMap></ncx>", compress_type=zd)
        z.writestr("OEBPS/libro.opf",
                   '<?xml version="1.0" encoding="UTF-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                   f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">{ident}</dc:identifier>'
                   f'<dc:title>{t}</dc:title><dc:language>{idioma}</dc:language>'
                   f'<meta property="dcterms:modified">{_fecha(pdf)}</meta>'
                   + ('<meta name="cover" content="portada-img"/>' if portada else "")
                   + f'</metadata><manifest>{"".join(manifiesto)}</manifest>'
                   f'<spine toc="ncx">{"".join(orden)}</spine></package>', compress_type=zd)
    temporal.replace(destino)


def _fecha(pdf: Path) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(pdf.stat().st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─── Markdown ─────────────────────────────────────────────────────────────────────────────────
def _md_texto(fragmento: str) -> str:
    """HTML en línea (<i>, <b>, <sup>, <br/>, <span class="capital">) → Markdown."""
    t = re.sub(r'<span class="capital">(.*?)</span>', r"\1", fragmento)
    t = re.sub(r"<span[^>]*doc-pagebreak[^>]*></span>", "", t)
    t = re.sub(r"<br\s*/?>", "<br>", t)
    t = re.sub(r"</?(?:span|a)[^>]*>", "", t)
    # Primero se escapan los caracteres que Markdown interpretaría (en el texto, no en las etiquetas).
    partes = re.split(r"(<[^>]+>)", t)
    t = "".join(x if x.startswith("<") else re.sub(r"([\\`*_\[\]#|])", r"\\\1", html.unescape(x)) for x in partes)
    t = re.sub(r"<b>(\s*)(.*?)(\s*)</b>", lambda m: f"{m[1]}**{m[2]}**{m[3]}" if m[2] else m[0], t)
    t = re.sub(r"<i>(\s*)(.*?)(\s*)</i>", lambda m: f"{m[1]}*{m[2]}*{m[3]}" if m[2] else m[0], t)
    t = t.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
    return re.sub(r"[ \t]+", " ", t).strip()


def _md_tabla(tabla: str) -> str:
    filas = re.findall(r"<tr>(.*?)</tr>", tabla, re.S)
    celdas = [[_md_texto(c) for c in re.findall(r"<t[hd]>(.*?)</t[hd]>", f, re.S)] for f in filas]
    if not celdas:
        return ""
    ancho = max(len(f) for f in celdas)
    celdas = [f + [""] * (ancho - len(f)) for f in celdas]
    cabecera = celdas[0] if "<thead>" in tabla else [""] * ancho
    cuerpo = celdas[1:] if "<thead>" in tabla else celdas
    lineas = ["| " + " | ".join(cabecera) + " |", "|" + "---|" * ancho]
    lineas += ["| " + " | ".join(f) + " |" for f in cuerpo]
    return "\n".join(lineas)


def libro_a_markdown(libro: Libro, titulo: str) -> str:
    """El libro entero en Markdown (CommonMark con tablas): títulos, párrafos, cursivas y negritas,
    tablas e imágenes (enlazadas a la carpeta `img/`). Las páginas del PDF quedan como comentarios
    («<!-- página 12 -->») que no se ven al leerlo."""
    salida = [f"# {_md_texto(html.escape(titulo))}", ""]
    for c in libro.capitulos:
        for trozo in c.cuerpo:
            pagina = re.match(r'<span epub:type="pagebreak"[^>]*title="(\d+)"', trozo)
            if pagina:
                salida += [f"<!-- página {pagina[1]} -->", ""]
                continue
            titulo_h = re.match(r"<h([1-3])[^>]*>(.*)</h\1>$", trozo, re.S)
            if titulo_h:
                salida += ["#" * (int(titulo_h[1]) + 1) + " " + _md_texto(titulo_h[2]), ""]
                continue
            imagen = re.match(r'<figure><img src="([^"]+)"', trozo)
            if imagen:
                salida += [f"![]({imagen[1]})", ""]
                continue
            if trozo.startswith("<table>"):
                salida += [_md_tabla(trozo), ""]
                continue
            # Párrafo (puede llevar dentro la marca de una página en la que continúa).
            for n in re.findall(r'doc-pagebreak[^>]*title="(\d+)"', trozo):
                salida += [f"<!-- página {n} -->"]
            texto = _md_texto(re.sub(r"^<p>|</p>$", "", trozo))
            if texto:
                salida += [texto, ""]
    return "\n".join(salida).rstrip() + "\n"


def crear_markdown(pdf: Path, destino: Path, titulo: str, original: Path | None = None,
                   paginas: list[int] | None = None) -> Path:
    """Escribe `destino` (.zip) con `<título>.md` y la carpeta `img/` con sus ilustraciones: se
    descomprime tal cual en una bóveda de Obsidian, en Foundry VTT o donde se quiera."""
    libro = leer_libro(pdf, original, paginas)
    nombre = re.sub(r'[\\/:*?"<>|]+', "_", titulo).strip() or "libro"
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    with zipfile.ZipFile(temporal, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{nombre}.md", libro_a_markdown(libro, titulo))
        for archivo, datos in libro.imagenes.values():
            z.writestr(archivo, datos, compress_type=zipfile.ZIP_STORED)
    temporal.replace(destino)
    return destino
