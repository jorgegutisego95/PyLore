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
- `concatenar`: une los PDF bilingües de los tramos en orden.
"""

from __future__ import annotations

import functools
import html
import io
import logging
import re
import statistics
from pathlib import Path

import pymupdf

# ─── guiones ───────────────────────────────────────────────────────────────────────────────────

log = logging.getLogger(__name__)

GUION = "-"


def _es_babeldoc(fuente: str) -> bool:
    return "Noto" in fuente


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
    """Palabras que aparecen en mitad de alguna línea (las de los bordes pueden ser trozos)."""
    voc: set[str] = set()
    for p in paginas:
        for bloque in _lineas(p):
            for ln in bloque:
                voc.update(w.lower() for w in _PALABRA.findall(_texto(ln))[1:-1])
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
            doc.save(temporal, garbage=3, deflate=True)
    if total:
        temporal.replace(pdf)
        log.info("Palabras partidas sin guion: %d (guion añadido).", total)
    return total



# ─── texto_pdf ─────────────────────────────────────────────────────────────────────────────────

def lineas(pagina: pymupdf.Page) -> list[dict]:
    """Líneas de la página con el número de bloque al que pertenecen (el PDF agrupa en un bloque
    las líneas de un mismo párrafo)."""
    return [dict(linea, bloque=i) for i, b in enumerate(pagina.get_text("dict")["blocks"]) for linea in b.get("lines", [])]


def tamano_habitual(lineas: list[dict]) -> float:
    tamanos = [round(s["size"], 1) for ln in lineas for s in ln["spans"] if len(s["text"].strip()) > 3]
    return statistics.median(tamanos) if tamanos else 10.0


def estilo(span: dict) -> tuple[bool, bool]:
    nombre = span["font"].lower()
    cursiva = bool(span["flags"] & 2) or "italic" in nombre or "oblique" in nombre or nombre.endswith("-it")
    negrita = bool(span["flags"] & 16) or "bold" in nombre
    return cursiva, negrita


def a_html(lineas: list[dict]) -> str:
    """Líneas del párrafo → HTML con <i>/<b>; une las palabras partidas con guion a final de línea."""
    partes = []
    for ln in lineas:
        texto_linea = []
        for sp in ln["spans"]:
            texto = html.escape(sp["text"])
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


def crear_historia(html_texto: str, carpeta: Path | None) -> pymupdf.Story:
    return pymupdf.Story(html=html_texto, archive=pymupdf.Archive(str(carpeta)) if carpeta else None)


def cabe(html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | None) -> bool:
    """¿Cabe el texto entero repartido entre las cajas? (Story solo avanza entre cajas si se dibuja,
    así que se dibuja en un documento desechable.)"""
    escritor = pymupdf.DocumentWriter(io.BytesIO())
    dispositivo = escritor.begin_page(pymupdf.Rect(0, 0, 2000, 3000))
    historia = crear_historia(html_texto, carpeta)
    cabe = False
    for caja in cajas:
        mas, _ = historia.place(caja)
        historia.draw(dispositivo)
        if not mas:
            cabe = True
            break
    escritor.end_page()
    escritor.close()
    return cabe


def dibujar_texto(pagina: pymupdf.Page, html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | None) -> None:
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
    doc.save(temporal, garbage=3, deflate=True)
    temporal.replace(destino)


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
