"""Guion en las palabras que BabelDOC parte al final de línea.

Cuando la traducción no cabe ni con la letra al mínimo, la maquetación de BabelDOC (compilada, sin
opciones para esto) parte palabras por cualquier letra y sin guion: «de s / u propia», «aq / uí».
En su PDF se distingue un corte normal (la línea acaba en espacio) de uno a mitad de palabra (acaba
en letra, llega al borde del párrafo y la siguiente línea empieza por minúscula). En estos últimos, PyLore dibuja
el guion que falta justo detrás de la última letra, con la misma letra, tamaño y color.

Solo se tocan líneas compuestas por BabelDOC (fuentes Noto): el texto que se queda sin traducir
conserva la fuente original y sus líneas no llevan espacio final.

Utilidades para leer párrafos de un PDF y componer texto traducido en su sitio.

Las usan los pasos que PyLore hace por su cuenta, fuera de BabelDOC (capitales decorativas y tablas
sin bordes): leer líneas con sus estilos, pasarlas a HTML (<i>, <b>) y componer HTML dentro de unas
cajas con la misma letra que BabelDOC (Noto Serif), ajustando el tamaño si no cabe.

Composición de PDF a partir de los tramos traducidos.

- `componer_mono`: el documento completo con la numeración original; las páginas ya traducidas
  se sustituyen por su traducción y el resto queda como en el original. Se usa para el PDF parcial
  de la vista previa y para el resultado final. Conserva el índice (marcadores) del original.
- `componer_bilingue`: monta el PDF bilingüe con el original y el traducido final.
- `concatenar`: une varios PDF en orden.
"""

from __future__ import annotations

import functools
import html
import io
import json
import logging
import re
import statistics
import unicodedata
from pathlib import Path

import pymupdf

# ─── guiones ───────────────────────────────────────────────────────────────────────────────────

log = logging.getLogger(__name__)

GUION = "-"


def _es_babeldoc(fuente: str) -> bool:
    """Texto compuesto por BabelDOC («Noto Serif Regular», con espacios). Lo que compone PyLore (tablas,
    capitales, párrafos recompuestos) lleva el nombre del archivo («NotoSerif-Regular») y no se toca:
    así, al reanudar un trabajo, un párrafo ya recompuesto no se vuelve a recomponer."""
    return fuente.startswith(("Noto Serif", "Noto Sans"))


@functools.lru_cache(maxsize=16)
def _archivo_fuente(fuente: str) -> str | None:
    """Archivo de Noto (caché de BabelDOC) que corresponde al nombre de fuente del PDF."""
    familia = "Sans" if "Sans" in fuente else "Serif"
    negrita, cursiva = "Bold" in fuente, "Italic" in fuente
    estilo = ("Bold" if negrita else "") + ("Italic" if cursiva else "") or "Regular"
    try:
        from babeldoc.assets.assets import get_font_and_metadata

        return str(get_font_and_metadata(f"Noto{familia}-{estilo}.ttf")[0])
    except Exception:  # noqa: BLE001 - sin la caché se usa una letra interna de MuPDF
        return None


_PALABRA = re.compile(r"\w+")


def _lineas(pagina: pymupdf.Page) -> list[list[dict]]:
    """Líneas de cada bloque con algún carácter, conservando los espacios finales."""
    datos = pagina.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
    return [[ln for ln in b.get("lines", []) if any(s["chars"] for s in ln["spans"])] for b in datos["blocks"]]


def _texto(linea: dict) -> str:
    return "".join(c["c"] for s in linea["spans"] for c in s["chars"])


def vocabulario(paginas: list[pymupdf.Page]) -> set[str]:
    """Palabras completas del documento: las de mitad de línea y las de los bordes que seguro no son
    trozos (la última si va seguida de espacio o puntuación; la primera si la línea anterior acababa
    en espacio o puntuación)."""
    voc: set[str] = set()
    for p in paginas:
        for bloque in _lineas(p):
            previa = ""
            for ln in bloque:
                texto = _texto(ln)
                palabras = _PALABRA.findall(texto)
                voc.update(w.lower() for w in palabras[1:-1])
                if palabras and (not previa or not previa[-1:].isalnum()):
                    voc.add(palabras[0].lower())
                if len(palabras) > 1 and not texto[-1:].isalnum():
                    voc.add(palabras[-1].lower())
                previa = texto
    return voc


def _es_corte(final: str, inicio: str, voc: set[str]) -> bool:
    """¿«final|inicio» es una palabra partida? Sí si la palabra unida existe en el documento, o si los
    trozos no existen como palabras; si ambos son palabras («estatuas|durante»), es un salto normal."""
    a, b = final.lower(), inicio.lower()
    if a + b in voc:
        return True
    return (a not in voc and b not in voc) or (len(a) <= 2 and a not in voc) or (len(b) <= 2 and b not in voc)


def cortes(pagina: pymupdf.Page, voc: set[str] | None = None) -> list[dict]:
    """Últimos caracteres de las líneas partidas a mitad de palabra (con su fuente, tamaño y color)."""
    voc = vocabulario([pagina]) if voc is None else voc
    salida = []
    lineas = _lineas(pagina)
    # Guiones ya puestos (al reanudar un trabajo el tramo vuelve a pasar por aquí): no se repiten.
    puestos = [(c["bbox"][0], c["origin"][1]) for bloque in lineas for ln in bloque for s in ln["spans"]
               for c in s["chars"] if c["c"] == GUION]
    for bloque in lineas:
        derecha = max((ln["bbox"][2] for ln in bloque), default=0)
        for actual, siguiente in zip(bloque, bloque[1:], strict=False):
            if abs(actual["dir"][1]) > 0.01 or siguiente["bbox"][1] <= actual["bbox"][1]:
                continue  # texto girado o líneas que no van una debajo de otra
            span = next(s for s in reversed(actual["spans"]) if s["chars"])
            primero = next(s for s in siguiente["spans"] if s["chars"])
            ultimo, inicial = span["chars"][-1], primero["chars"][0]
            if not (_es_babeldoc(span["font"]) and _es_babeldoc(primero["font"])):
                continue
            llena = derecha - ultimo["bbox"][2] < span["size"] * 4  # BabelDOC la cortó por falta de sitio
            if not (llena and ultimo["c"].isalpha() and inicial["c"].isalpha() and inicial["c"].islower()):
                continue
            final, inicio = _PALABRA.findall(_texto(actual))[-1], _PALABRA.findall(_texto(siguiente))[0]
            ya = any(abs(x - ultimo["bbox"][2]) < 1 and abs(y - ultimo["origin"][1]) < 1 for x, y in puestos)
            if not ya and _es_corte(final, inicio, voc):
                salida.append({"x": ultimo["bbox"][2], "y": ultimo["origin"][1], "fuente": span["font"],
                               "tamano": span["size"], "color": span["color"], "palabra": f"{final}|{inicio}"})
    return salida


def reparar(pdf: Path, indices: list[int] | None = None) -> int:
    """Añade el guion que falta en las palabras partidas. Devuelve cuántos guiones se han puesto."""
    total = 0
    with pymupdf.open(pdf) as doc:
        voc = vocabulario(list(doc))
        for i in indices if indices is not None else range(doc.page_count):
            if i >= doc.page_count:
                continue
            pagina = doc[i]
            nombres: dict[str, str] = {}
            for c in cortes(pagina, voc):
                archivo = _archivo_fuente(c["fuente"])
                if archivo:
                    if archivo not in nombres:
                        nombres[archivo] = f"guion{len(nombres)}"
                        pagina.insert_font(fontname=nombres[archivo], fontfile=archivo)
                    nombre = nombres[archivo]
                else:
                    nombre = "tiro"
                r, g, b = (c["color"] >> 16) & 255, (c["color"] >> 8) & 255, c["color"] & 255
                pagina.insert_text((c["x"], c["y"]), GUION, fontname=nombre, fontsize=c["tamano"],
                                   color=(r / 255, g / 255, b / 255))
                total += 1
        if total:
            temporal = pdf.with_suffix(".guiones.pdf")
            doc.save(temporal, garbage=4, deflate=True)
    if total:
        temporal.replace(pdf)
        log.info("Palabras partidas sin guion: %d (guion añadido).", total)
    return total



# ─── párrafos recompuestos ────────────────────────────────────────────────────────────────────
# Un párrafo con palabras partidas por cualquier letra se vuelve a componer entero: mismo sitio, corte
# por palabras y UN tamaño de letra para todo el párrafo (si no cabe, se reduce todo, no la última
# frase). Puede crecer hacia el hueco libre de debajo. Si ni así cabe, se queda como está (con guion).
REDUCCION_PARRAFO = 0.8


def _fuentes_noto(familia: str) -> tuple[Path | None, str]:
    """Carpeta y CSS @font-face de Noto Serif o Noto Sans (las letras de BabelDOC), si están en su caché."""
    try:
        from babeldoc.assets.assets import get_font_and_metadata

        archivos = {e: Path(get_font_and_metadata(f"Noto{familia}-{e}.ttf")[0])
                    for e in ("Regular", "Italic", "Bold", "BoldItalic")}
    except Exception:  # noqa: BLE001
        return None, ""
    css = "".join(
        f"@font-face {{font-family: pylore; src: url({a.name}); font-style: {'italic' if 'Italic' in e else 'normal'}; "
        f"font-weight: {'bold' if 'Bold' in e else 'normal'};}}"
        for e, a in archivos.items()
    )
    return archivos["Regular"].parent, css


def _recomponible(spans: list[dict]) -> bool:
    """¿Se puede volver a componer en Noto? Sí si casi todo es texto de BabelDOC y lo que conserva la
    letra original (nombres en negrita, «CL», tiradas…) son caracteres corrientes, no símbolos ni
    glifos privados (que Noto no tiene)."""
    noto = sum(len(s["chars"]) for s in spans if _es_babeldoc(s["font"]))
    total = sum(len(s["chars"]) for s in spans)
    if not total or noto < total * 0.7:
        return False
    for s in spans:
        if not _es_babeldoc(s["font"]):
            if "symbol" in s["font"].lower() or "dingbat" in s["font"].lower():
                return False
            if any(unicodedata.category(c["c"])[0] not in "LNPZS" or unicodedata.category(c["c"]) == "Co" for c in s["chars"]):
                return False
    return True


def _parrafos_del_bloque(bloque: list[dict]) -> list[list[dict]]:
    """Las líneas de un bloque, separadas en párrafos por los huecos verticales."""
    parrafos: list[list[dict]] = []
    for ln in bloque:
        alto = ln["bbox"][3] - ln["bbox"][1]
        if parrafos and ln["bbox"][1] - parrafos[-1][-1]["bbox"][3] <= alto * 0.5 and ln["bbox"][1] > parrafos[-1][-1]["bbox"][1]:
            parrafos[-1].append(ln)
        else:
            parrafos.append([ln])
    return parrafos


def _html_linea(ln: dict, tamano_base: float | None = None) -> str:
    """Texto de la línea con sus cursivas y negritas. Con `tamano_base`, el texto con otra letra (un 12 %
    más grande o más pequeña) va en un `<span>` con su tamaño: lo usa el editor para no perderlo."""
    partes = []
    previo = None
    for sp in ln["spans"]:
        crudo = "".join(c["c"] for c in sp["chars"])
        # BabelDOC deja a veces el espacio entre dos tramos (normal y cursiva) como un hueco, sin
        # carácter: al recomponer salía «fromholy smite». Un hueco visible entre tramos es un espacio.
        if previo is not None and crudo and sp["chars"] and previo["chars"]:
            hueco = sp["chars"][0]["bbox"][0] - previo["chars"][-1]["bbox"][2]
            if hueco > sp["size"] * 0.15 and not previo["chars"][-1]["c"].isspace() and not crudo[0].isspace():
                partes.append(" ")
        if sp["chars"]:
            previo = sp
        texto = html.escape(crudo)
        cursiva, negrita = estilo(sp)
        if cursiva and texto.strip():
            texto = f"<i>{texto}</i>"
        if negrita and texto.strip():
            texto = f"<b>{texto}</b>"
        if tamano_base and texto.strip() and abs(sp["size"] / tamano_base - 1) > 0.12:
            texto = f'<span style="font-size:{sp["size"]:.1f}px">{texto}</span>'
        partes.append(texto)
    return "".join(partes).replace("</i><i>", "").replace("</b><b>", "")


def _html_parrafo(lineas: list[dict], partidas: set[int], tamano_base: float | None = None) -> str:
    """Texto del párrafo con sus cursivas y negritas; las palabras partidas (por BabelDOC o con guion
    a final de línea) se vuelven a unir."""
    unido = ""
    for i, ln in enumerate(lineas):
        parte = _html_linea(ln, tamano_base).strip()
        if not unido:
            unido = parte
        elif i - 1 in partidas:
            unido = re.sub(r"[-\u00ad](</[ib]>)?$", r"\1", unido) + parte
        elif re.search(r"\w[-\u00ad](</[ib]>)?$", unido) and re.match(r"(<[ib]>)?[a-záéíóúñü]", parte):
            unido = re.sub(r"[-\u00ad](</[ib]>)?$", r"\1", unido) + parte
        else:
            unido = f"{unido} {parte}"
    return re.sub(r"\s+", " ", unido).strip()


def _hueco_debajo(pagina: pymupdf.Page, caja: pymupdf.Rect, otras: list[pymupdf.Rect]) -> float:
    """Hasta dónde puede crecer `caja` hacia abajo sin pisar otro texto, una imagen o un dibujo."""
    limite = pagina.rect.height - 30
    for r in otras:
        if r.y0 >= caja.y1 - 1 and r.x0 < caja.x1 - 1 and r.x1 > caja.x0 + 1:
            limite = min(limite, r.y0 - 2)
    return max(caja.y1, limite)


def recomponer(pdf: Path, indices: list[int] | None = None) -> int:
    """Recompone los párrafos con palabras partidas a mitad. Devuelve cuántos párrafos ha recompuesto."""
    total = 0
    with pymupdf.open(pdf) as doc:
        voc = vocabulario(list(doc))
        for i in indices if indices is not None else range(doc.page_count):
            if i < doc.page_count:
                total += _recomponer_pagina(doc[i], voc)
        if total:
            temporal = pdf.with_suffix(".parrafos.pdf")
            doc.save(temporal, garbage=4, deflate=True)
    if total:
        temporal.replace(pdf)
        log.info("Párrafos recompuestos (palabras partidas): %d.", total)
    return total


def _recomponer_pagina(pagina: pymupdf.Page, voc: set[str]) -> int:
    marcas = {(round(c["x"], 1), round(c["y"], 1)) for c in cortes(pagina, voc)}
    if not marcas:
        return 0
    bloques = _lineas(pagina)
    graficos = [pymupdf.Rect(im["bbox"]) for im in pagina.get_image_info()]
    graficos += [d["rect"] for d in pagina.get_drawings() if d["rect"].width > 2 and d["rect"].height > 2]
    planes = []
    for bloque in bloques:
        for lineas in _parrafos_del_bloque(bloque):
            partidas = set()
            for k, ln in enumerate(lineas[:-1]):
                span = next(s for s in reversed(ln["spans"]) if s["chars"])
                ultimo = span["chars"][-1]
                if (round(ultimo["bbox"][2], 1), round(ultimo["origin"][1], 1)) in marcas:
                    partidas.add(k)
            if not partidas:
                continue
            spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
            if not _recomponible(spans) or any(abs(ln["dir"][1]) > 0.01 for ln in lineas):
                continue
            caja = pymupdf.Rect(lineas[0]["bbox"])
            for ln in lineas[1:]:
                caja |= pymupdf.Rect(ln["bbox"])
            propias = {id(ln) for ln in lineas}
            otras = [pymupdf.Rect(ln["bbox"]) for b in bloques for ln in b if id(ln) not in propias] + graficos
            abajo = _hueco_debajo(pagina, caja, otras)
            tamano = statistics.median(s["size"] for s in spans)
            color = statistics.mode(s["color"] for s in spans)
            derecha = caja.x1
            llenas = sum(1 for ln in lineas[:-1] if derecha - ln["bbox"][2] < tamano * 1.5)
            alineacion = "justify" if len(lineas) > 1 and llenas >= (len(lineas) - 1) * 0.7 else "left"
            planes.append((lineas, partidas, caja, abajo, tamano, color, alineacion,
                           "Sans" if "Sans" in spans[0]["font"] else "Serif"))
    hechos = []
    for lineas, partidas, caja, abajo, tamano, color, alineacion, familia in planes:
        carpeta, css = _fuentes_noto(familia)
        texto = _html_parrafo(lineas, partidas)
        destino = pymupdf.Rect(caja.x0, caja.y0, caja.x1 + 0.5, abajo)
        t = tamano
        while t >= tamano * REDUCCION_PARRAFO:
            if cabe(html_parrafo(texto, t, color, css, alineacion=alineacion), [destino], carpeta):
                break
            t -= 0.2
        else:
            continue  # ni reduciendo cabe: se deja como estaba (llevará el guion)
        hechos.append((lineas, html_parrafo(texto, t, color, css, alineacion=alineacion), destino, carpeta))
    if not hechos:
        return 0
    for lineas, *_ in hechos:
        for ln in lineas:
            r = pymupdf.Rect(ln["bbox"])
            margen = r.height * 0.25  # las líneas vecinas se solapan un poco: que no se borre ninguna
            pagina.add_redact_annot(pymupdf.Rect(r.x0, r.y0 + margen, r.x1, r.y1 - margen))
    pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    for _parrafo, html_texto, destino, carpeta in hechos:
        dibujar_texto(pagina, html_texto, [destino], carpeta)
    return len(hechos)


# ─── texto_pdf ─────────────────────────────────────────────────────────────────────────────────

def lineas(pagina: pymupdf.Page) -> list[dict]:
    """Líneas de la página con el número de bloque al que pertenecen (el PDF agrupa en un bloque
    las líneas de un mismo párrafo)."""
    return [dict(linea, bloque=i) for i, b in enumerate(pagina.get_text("dict")["blocks"]) for linea in b.get("lines", [])]


def tamano_dominante(spans: list[dict]) -> float:
    """Tamaño de la mayor parte del texto (cuenta por caracteres: una llamada de nota volada no lo baja)."""
    pesos: dict[float, int] = {}
    for sp in spans:
        tam = round(sp.get("size", 10.0), 1)
        pesos[tam] = pesos.get(tam, 0) + len(sp["text"].strip())
    return max(pesos, key=pesos.get) if pesos else 10.0


def tamano_habitual(lineas: list[dict]) -> float:
    tamanos = [round(s["size"], 1) for ln in lineas for s in ln["spans"] if len(s["text"].strip()) > 3]
    return statistics.median(tamanos) if tamanos else 10.0


def estilo(span: dict) -> tuple[bool, bool]:
    nombre = span["font"].lower()
    cursiva = bool(span["flags"] & 2) or "italic" in nombre or "oblique" in nombre or nombre.endswith("-it")
    negrita = bool(span["flags"] & 16) or any(p in nombre for p in ("bold", "black", "heavy", "semibold", "demi"))
    return cursiva, negrita


_RE_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # p. ej. un «\x07» suelto en el PDF


def a_html(lineas: list[dict]) -> str:
    """Líneas del párrafo → HTML con <i>/<b>; une las palabras partidas con guion a final de línea."""
    partes = []
    base = tamano_dominante([sp for ln in lineas for sp in ln["spans"]])
    for ln in lineas:
        texto_linea = []
        for sp in ln["spans"]:
            texto = html.escape(_RE_CONTROL.sub("", sp["text"]))
            if sp.get("size", base) < base * 0.8 and re.fullmatch(r"\s*[\d*†‡]{1,3}\s*", sp["text"]):
                texto_linea.append(f"<sup>{texto.strip()}</sup>")  # llamada de nota volada
                continue
            cursiva, negrita = estilo(sp)
            if cursiva:
                texto = f"<i>{texto}</i>"
            if negrita:
                texto = f"<b>{texto}</b>"
            texto_linea.append(texto)
        partes.append("".join(texto_linea).strip())
    unido = ""
    for parte in partes:
        if re.search(r"\w-(</[ib]>)?$", unido):  # «charac-» + «ters» → «characters»
            unido = re.sub(r"-(</[ib]>)?$", r"\1", unido) + parte
        else:
            unido = f"{unido} {parte}" if unido else parte
    return re.sub(r"\s+", " ", unido).strip()


def fuentes_serif() -> tuple[Path | None, str]:
    """Carpeta y CSS @font-face de Noto Serif (la letra que usa BabelDOC), si está en su caché."""
    try:
        from babeldoc.assets.assets import get_font_and_metadata

        archivos = {estilo: Path(get_font_and_metadata(f"NotoSerif-{estilo}.ttf")[0])
                    for estilo in ("Regular", "Italic", "Bold", "BoldItalic")}
    except Exception:  # noqa: BLE001 - sin ellas se usa la serif interna de MuPDF
        return None, ""
    css = "".join(
        f"@font-face {{font-family: pylore; src: url({a.name}); font-style: {'italic' if 'Italic' in e else 'normal'}; "
        f"font-weight: {'bold' if 'Bold' in e else 'normal'};}}"
        for e, a in archivos.items()
    )
    return archivos["Regular"].parent, css


def html_parrafo(cuerpo: str, tamano: float, color: int, css_fuentes: str, alineacion: str = "justify") -> str:
    """Párrafo HTML con la letra de la página. El tamaño va en `px`: en MuPDF, 1 px = 1 punto del PDF
    (con `pt` la letra saldría un 33 % más grande)."""
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    familia = "pylore, serif" if css_fuentes else "serif"
    return (f"<style>body {{ margin: 0; padding: 0; }} {css_fuentes}</style><p style=\"font-family: {familia}; font-size: {tamano:.2f}px; "
            f"text-align: {alineacion}; margin: 0; line-height: 1.2; color: rgb({r},{g},{b});\">{cuerpo}</p>")


def crear_historia(html_texto: str, carpeta: Path | list[Path | None] | None) -> pymupdf.Story:
    """Story con los archivos que usa el HTML: las fuentes y, si se pasan varias carpetas, también los
    iconos de dentro del texto."""
    carpetas = [c for c in (carpeta if isinstance(carpeta, list) else [carpeta]) if c]
    if not carpetas:
        return pymupdf.Story(html=html_texto)
    archivo = pymupdf.Archive()
    for c in carpetas:
        archivo.add(str(c))
    return pymupdf.Story(html=html_texto, archive=archivo)


def cabe(html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | list[Path | None] | None) -> bool:
    """¿Cabe el texto entero repartido entre las cajas? (Story solo avanza entre cajas si se dibuja,
    así que se dibuja en un documento desechable.) Una palabra más ancha que la caja no cabe: MuPDF no
    la parte y se saldría por la derecha, cortada."""
    escritor = pymupdf.DocumentWriter(io.BytesIO())
    dispositivo = escritor.begin_page(pymupdf.Rect(0, 0, 2000, 3000))
    historia = crear_historia(html_texto, carpeta)
    cabe = False
    for caja in cajas:
        mas, lleno = historia.place(caja)
        historia.draw(dispositivo)
        if pymupdf.Rect(lleno).x1 > caja.x1 + 0.5:
            break
        if not mas:
            cabe = True
            break
    escritor.end_page()
    escritor.close()
    return cabe


def dibujar_texto(pagina: pymupdf.Page, html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | list[Path | None] | None) -> None:
    """Compone el HTML repartido entre las cajas en una página temporal y la superpone (vectorial)."""
    memoria = io.BytesIO()
    escritor = pymupdf.DocumentWriter(memoria)
    dispositivo = escritor.begin_page(pagina.rect)
    historia = crear_historia(html_texto, carpeta)
    for caja in cajas:
        mas, _ = historia.place(caja)
        historia.draw(dispositivo)
        if not mas:
            break
    escritor.end_page()
    escritor.close()
    with pymupdf.open("pdf", memoria.getvalue()) as temporal:
        pagina.show_pdf_page(pagina.rect, temporal, 0)



# ─── composicion ───────────────────────────────────────────────────────────────────────────────

def _guardar(doc: pymupdf.Document, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    doc.save(temporal, garbage=4, deflate=True)
    from .. import system

    system.reemplazar(temporal, destino)


def componer_mono(original: Path, traducidas: dict[int, tuple[Path, int]], destino: Path) -> None:
    """`traducidas`: página original (base 1) → (PDF del tramo, índice de página en ese PDF, base 0)."""
    abiertos: dict[Path, pymupdf.Document] = {}
    try:
        with pymupdf.open(original) as orig:
            nuevo = pymupdf.open()
            total = orig.page_count
            n = 1
            while n <= total:
                if n in traducidas:
                    fuente, indice = traducidas[n]
                    doc = abiertos.get(fuente) or abiertos.setdefault(fuente, pymupdf.open(fuente))
                    # Agrupa páginas consecutivas del mismo tramo en una sola inserción.
                    fin = n
                    while fin + 1 <= total and fin + 1 in traducidas and traducidas[fin + 1][0] == fuente and traducidas[fin + 1][1] == indice + (fin + 1 - n):
                        fin += 1
                    nuevo.insert_pdf(doc, from_page=indice, to_page=indice + (fin - n))
                else:
                    fin = n
                    while fin + 1 <= total and fin + 1 not in traducidas:
                        fin += 1
                    nuevo.insert_pdf(orig, from_page=n - 1, to_page=fin - 1)
                n = fin + 1
            try:
                toc = orig.get_toc(simple=False)
                if toc:
                    nuevo.set_toc(toc)
            except Exception as exc:  # noqa: BLE001 - un índice raro no debe impedir el resultado
                log.warning("No se pudo copiar el índice del PDF: %s", exc)
            _guardar(nuevo, destino)
            nuevo.close()
    finally:
        for d in abiertos.values():
            d.close()


# ─── marcadores (índice del lector de PDF) ─────────────────────────────────────────────────────
def prompt_marcadores(titulos: list[str], nombre_destino: str) -> str:
    entradas = [{"id": str(i), "input": t} for i, t in enumerate(titulos)]
    return (
        f"Translate each item's 'input' into {nombre_destino}, following all the rules above. The items are the "
        "bookmarks (outline) of a book: chapter and section titles. Keep each one as short as the original and use "
        "the same capitalization style as a title in that language. "
        'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def leer_marcadores(respuesta: str, total: int) -> dict[int, str]:
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return {}
    salida = {}
    for d in datos if isinstance(datos, list) else []:
        if isinstance(d, dict) and isinstance(d.get("output"), str) and d["output"].strip() and str(d.get("id", "")).isdigit():
            i = int(d["id"])
            if 0 <= i < total:
                salida[i] = d["output"].strip()
    return salida


def _niveles_validos(toc: list[list]) -> list[list]:
    """Un índice en el que cada nivel sube como mucho de uno en uno (lo exige el formato PDF)."""
    salida, previo = [], 0
    for entrada in toc:
        nivel = max(1, min(entrada[0], previo + 1))
        salida.append([nivel, *entrada[1:]])
        previo = nivel
    return salida


def poner_marcadores(pdf: Path, toc: list[list], paginas: list[int] | None = None) -> None:
    """Escribe el índice `toc` ([nivel, título, página, …]) en `pdf`. Con `paginas` (las páginas del
    original que contiene, en orden, como el bilingüe), cada entrada apunta a su posición en ese PDF y
    las de páginas que no están se quitan."""
    if paginas is not None:
        posicion = {p: i + 1 for i, p in enumerate(paginas)}
        toc = [[e[0], e[1], posicion[e[2]]] for e in toc if e[2] in posicion]
    else:
        toc = [list(e[:3]) for e in toc]
    with pymupdf.open(pdf) as doc:
        toc = [e for e in toc if 1 <= e[2] <= doc.page_count]
        doc.set_toc(_niveles_validos(toc))
        temporal = pdf.with_name(pdf.name + ".tmp")
        doc.save(temporal, garbage=4, deflate=True)
    temporal.replace(pdf)


def componer_bilingue(original: Path, mono: Path, paginas: list[int], destino: Path, alterno: bool = False,
                      traduccion_primero: bool = False) -> None:
    """PDF bilingüe con las `paginas` (base 1) del original y del traducido `mono` (numerado como el
    original): cada página del original al lado de su traducción o, con `alterno`, una detrás de otra.
    Se monta con el traducido final, así lleva los mismos arreglos (palabras partidas, capitales,
    tablas, listas, párrafos corregidos)."""
    nuevo = pymupdf.open()
    with pymupdf.open(original) as d_o, pymupdf.open(mono) as d_m:
        for n in paginas:
            if not (1 <= n <= d_o.page_count and n <= d_m.page_count):
                continue
            fuentes = [(d_o, n - 1), (d_m, n - 1)]
            if traduccion_primero:
                fuentes.reverse()
            if alterno:
                for doc, i in fuentes:
                    nuevo.insert_pdf(doc, from_page=i, to_page=i)
                continue
            rects = [doc[i].rect for doc, i in fuentes]
            pagina = nuevo.new_page(width=sum(r.width for r in rects), height=max(r.height for r in rects))
            x = 0.0
            for (doc, i), r in zip(fuentes, rects, strict=True):
                pagina.show_pdf_page(pymupdf.Rect(x, 0, x + r.width, r.height), doc, i)
                x += r.width
    _guardar(nuevo, destino)
    nuevo.close()


def concatenar(pdfs: list[Path], destino: Path) -> None:
    nuevo = pymupdf.open()
    for ruta in pdfs:
        with pymupdf.open(ruta) as d:
            nuevo.insert_pdf(d)
    _guardar(nuevo, destino)
    nuevo.close()


def dividir_en_tramos(paginas: list[int], tamano: int) -> list[list[int]]:
    if tamano <= 0 or len(paginas) <= tamano:
        return [list(paginas)]
    return [paginas[i : i + tamano] for i in range(0, len(paginas), tamano)]
