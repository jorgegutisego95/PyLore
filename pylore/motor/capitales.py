"""Capitales decorativas (letra inicial grande): se conservan con su adorno en la traducción.

BabelDOC trata la capital y las líneas que tiene a su lado como bloques aparte: la letra se traduce
sola («T» → «L»), el resto de la palabra se queda en el original («his»), las líneas de al lado se
encogen hasta quedar diminutas y la capital acaba pisando el título. Por eso PyLore se encarga de
esos párrafos de principio a fin:

1. **Antes de traducir** (`preparar`): en una copia del PDF se quitan la capital y su párrafo, y se
   guarda el texto original con sus cursivas y negritas. BabelDOC traduce el resto de la página.
2. **Después de cada tramo**: el motor traduce esos párrafos en una sola petición (`prompt_traduccion`
   / `leer_traducciones`) y `restaurar` dibuja la nueva capital («E» de «Esta aventura…») con la fuente
   decorativa del propio PDF, en el mismo sitio, y compone el texto traducido a su alrededor con la
   misma letra que usa BabelDOC (Noto Serif), al tamaño del original.

La fuente decorativa se toma del PDF original (nunca se distribuye con PyLore). Si no tiene la letra
que hace falta (p. ej. mayúsculas con tilde), se usa la letra sin tilde; si tampoco, una serif.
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
from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf

log = logging.getLogger("pylore.motor.capitales")

FACTOR_TAMANO = 2.5  # una capital mide al menos 2,5 veces el texto normal
TOLERANCIA = 6.0  # puntos de margen al buscar el párrafo junto a la capital
REDUCCION_MAXIMA = 0.75  # si el texto traducido no cabe, se reduce como mucho al 75 %


@dataclass
class Capital:
    pagina: int  # 1-based, en el PDF original
    letra: str
    bbox: tuple[float, float, float, float]  # caja de la capital
    tamano: float
    color: int
    fuente: str  # nombre de la fuente decorativa en el PDF
    archivo_fuente: str  # ruta donde se guardó la fuente extraída ("" si no se pudo)
    texto: tuple[float, float, float, float]  # caja de las líneas del párrafo
    tamano_texto: float  # tamaño de letra del párrafo
    color_texto: int
    original: str  # párrafo original con la letra de la capital delante, en HTML (<i>, <b>)

    @property
    def clave(self) -> str:
        return f"p{self.pagina}-{round(self.bbox[0])}-{round(self.bbox[1])}"


# --- Detección ---------------------------------------------------------------------------
def _lineas(pagina: pymupdf.Page) -> list[dict]:
    """Líneas de la página con el número de bloque al que pertenecen (el PDF agrupa en un bloque
    las líneas de un mismo párrafo)."""
    return [dict(linea, bloque=i) for i, b in enumerate(pagina.get_text("dict")["blocks"]) for linea in b.get("lines", [])]


def _tamano_habitual(lineas: list[dict]) -> float:
    tamanos = [round(s["size"], 1) for ln in lineas for s in ln["spans"] if len(s["text"].strip()) > 3]
    return statistics.median(tamanos) if tamanos else 10.0


def _estilo(span: dict) -> tuple[bool, bool]:
    nombre = span["font"].lower()
    cursiva = bool(span["flags"] & 2) or "italic" in nombre or "oblique" in nombre or nombre.endswith("-it")
    negrita = bool(span["flags"] & 16) or "bold" in nombre
    return cursiva, negrita


def _a_html(lineas: list[dict]) -> str:
    """Líneas del párrafo → HTML con <i>/<b>; une las palabras partidas con guion a final de línea."""
    partes = []
    for ln in lineas:
        texto_linea = []
        for sp in ln["spans"]:
            texto = html.escape(sp["text"])
            cursiva, negrita = _estilo(sp)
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


def detectar(pagina: pymupdf.Page) -> list[dict]:
    """Capitales de una página: una sola letra muy grande con, a su derecha, al menos dos líneas de
    un párrafo que empieza en minúscula. Devuelve la capital, las líneas del párrafo y sus cajas."""
    lineas = _lineas(pagina)
    normal = _tamano_habitual(lineas)
    encontradas = []
    for linea in lineas:
        for s in linea["spans"]:
            letra = s["text"].strip()
            if len(letra) != 1 or not letra.isalpha() or s["size"] < normal * FACTOR_TAMANO:
                continue
            x0, y0, x1, y1 = s["bbox"]
            candidatas = [ln for ln in lineas if abs(ln["bbox"][0] - x1) <= TOLERANCIA * 2 and y0 - TOLERANCIA <= ln["bbox"][1] <= y1
                          and ln["spans"] and ln["spans"][0]["text"][:1].islower()]
            if not candidatas:
                continue
            primera = min(candidatas, key=lambda ln: ln["bbox"][1])
            # Una capital ocupa varias líneas (así no se confunde con un pie como «Page 2»).
            al_lado = [ln for ln in lineas if ln["bloque"] == primera["bloque"] and abs(ln["bbox"][0] - x1) <= TOLERANCIA * 2
                       and ln["bbox"][1] < y1]
            if len(al_lado) < 2:
                continue
            cuerpo = sorted((ln for ln in lineas if ln["bloque"] == primera["bloque"] and ln["bbox"][1] >= primera["bbox"][1] - 1),
                            key=lambda ln: ln["bbox"][1])
            caja = pymupdf.Rect(cuerpo[0]["bbox"])
            for ln in cuerpo:
                caja |= pymupdf.Rect(ln["bbox"])
            spans = [sp for ln in cuerpo for sp in ln["spans"]]
            encontradas.append({"span": s, "lineas": cuerpo, "texto": tuple(caja),
                                "tamano_texto": round(statistics.median(sp["size"] for sp in spans), 1),
                                "color_texto": statistics.mode(sp["color"] for sp in spans)})
    return encontradas


# --- Antes de traducir ---------------------------------------------------------------------
def preparar(pdf: Path, destino: Path, paginas: list[int], carpeta_fuentes: Path) -> list[Capital]:
    """Copia de `pdf` sin las capitales ni sus párrafos (los traduce y compone PyLore). Devuelve las
    capitales encontradas; si no hay ninguna, no se escribe `destino`."""
    capitales: list[Capital] = []
    doc = pymupdf.open(pdf)
    try:
        for n in paginas:
            pagina = doc[n - 1]
            halladas = detectar(pagina)
            if not halladas:
                continue
            fuentes = {nombre.split("+")[-1]: xref for xref, _e, _t, nombre, *_ in pagina.get_fonts()}
            for h in halladas:
                s = h["span"]
                nombre_corto = s["font"].split("+")[-1]
                archivo = ""
                if nombre_corto in fuentes:
                    try:
                        _n, ext, _sub, datos = doc.extract_font(fuentes[nombre_corto])
                        if datos:
                            ruta = carpeta_fuentes / f"capital-{fuentes[nombre_corto]}.{ext or 'ttf'}"
                            ruta.write_bytes(datos)
                            archivo = str(ruta)
                    except Exception:  # noqa: BLE001 - sin la fuente se usará una serif
                        log.warning("No se pudo extraer la fuente de la capital %s", nombre_corto)
                letra = s["text"].strip()
                capitales.append(Capital(
                    pagina=n, letra=letra, bbox=tuple(s["bbox"]), tamano=s["size"], color=s["color"],
                    fuente=nombre_corto, archivo_fuente=archivo, texto=h["texto"], tamano_texto=h["tamano_texto"],
                    color_texto=h["color_texto"], original=html.escape(letra) + _a_html(h["lineas"]),
                ))
                # La capital se borra solo en su parte baja: la de arriba suele invadir el título.
                x0, y0, x1, y1 = s["bbox"]
                pagina.add_redact_annot(pymupdf.Rect(x0, y0 + (y1 - y0) * 0.35, x1, y1))
                for ln in h["lineas"]:
                    pagina.add_redact_annot(pymupdf.Rect(ln["bbox"]))
            pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        if capitales:
            doc.save(destino, garbage=3, deflate=True)
            log.info("Capitales decorativas: %d (PyLore las traduce y compone conservando el adorno).", len(capitales))
        return capitales
    finally:
        doc.close()


def guardar(capitales: list[Capital], ruta: Path) -> None:
    ruta.write_text(json.dumps([asdict(c) for c in capitales], ensure_ascii=False), encoding="utf-8")


def cargar(ruta: Path) -> list[Capital]:
    try:
        return [Capital(**{**d, "bbox": tuple(d["bbox"]), "texto": tuple(d["texto"])})
                for d in json.loads(ruta.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []


# --- Traducción (una petición por tramo) ---------------------------------------------------
def prompt_traduccion(capitales: list[Capital], nombre_destino: str) -> str:
    entradas = [{"id": i, "input": c.original} for i, c in enumerate(capitales)]
    return (
        f"Translate each item's 'input' into {nombre_destino}, following all the rules above. Each input is a whole "
        "paragraph that starts with its decorative initial letter. Keep the <i> and <b> tags around the same words. "
        'Return only a JSON array: [{"id": 0, "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def leer_traducciones(respuesta: str, capitales: list[Capital]) -> dict[str, str]:
    """Respuesta JSON del modelo → {clave de la capital: párrafo traducido}. Ignora lo que no encaje."""
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return {}
    salida = {}
    for d in datos if isinstance(datos, list) else []:
        if isinstance(d, dict) and isinstance(d.get("id"), int) and 0 <= d["id"] < len(capitales) and isinstance(d.get("output"), str):
            salida[capitales[d["id"]].clave] = d["output"].strip()
    return salida


# --- Después de traducir --------------------------------------------------------------------
def _sin_tilde(letra: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", letra) if unicodedata.category(c) != "Mn")


def _fuentes_serif() -> tuple[Path | None, str]:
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


def _html_parrafo(cuerpo: str, tamano: float, color: int, css_fuentes: str) -> str:
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    familia = "pylore, serif" if css_fuentes else "serif"
    return (f"<style>{css_fuentes}</style><p style=\"font-family: {familia}; font-size: {tamano:.2f}px; text-align: justify; "
            f"margin: 0; line-height: 1.2; color: rgb({r},{g},{b});\">{cuerpo}</p>")


def _historia(html_texto: str, carpeta: Path | None) -> pymupdf.Story:
    return pymupdf.Story(html=html_texto, archive=pymupdf.Archive(str(carpeta)) if carpeta else None)


def _cabe(html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | None) -> bool:
    """¿Cabe el texto entero repartido entre las cajas? (Story solo avanza entre cajas si se dibuja,
    así que se dibuja en un documento desechable.)"""
    escritor = pymupdf.DocumentWriter(io.BytesIO())
    dispositivo = escritor.begin_page(pymupdf.Rect(0, 0, 2000, 3000))
    historia = _historia(html_texto, carpeta)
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


def _dibujar_texto(pagina: pymupdf.Page, html_texto: str, cajas: list[pymupdf.Rect], carpeta: Path | None) -> None:
    """Compone el HTML repartido entre las cajas en una página temporal y la superpone (vectorial)."""
    memoria = io.BytesIO()
    escritor = pymupdf.DocumentWriter(memoria)
    dispositivo = escritor.begin_page(pagina.rect)
    historia = _historia(html_texto, carpeta)
    for caja in cajas:
        mas, _ = historia.place(caja)
        historia.draw(dispositivo)
        if not mas:
            break
    escritor.end_page()
    escritor.close()
    with pymupdf.open("pdf", memoria.getvalue()) as temporal:
        pagina.show_pdf_page(pagina.rect, temporal, 0)


def _primera_letra(traduccion: str) -> tuple[str, str]:
    """Separa la primera letra visible del resto, sin romper las etiquetas <i>/<b> iniciales."""
    m = re.match(r"^((?:\s|<[^>]+>)*)([^\s<])", traduccion)
    if not m:
        return "", traduccion
    return m.group(2), traduccion[: m.start(2)] + traduccion[m.end(2):]


@functools.lru_cache(maxsize=256)
def _tiene_dibujo(archivo_fuente: str, letra: str) -> bool:
    """¿Tiene la letra un dibujo de verdad? Las fuentes que vienen dentro de un PDF suelen estar
    recortadas: conservan las 26 letras en su tabla, pero solo dibujan las que usa el documento."""
    fuente = pymupdf.Font(fontfile=archivo_fuente)
    if not fuente.has_glyph(ord(letra)):
        return False
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=60, height=60)
        pagina.insert_font(fontname="prueba", fontfile=archivo_fuente)
        pagina.insert_text((5, 50), letra, fontname="prueba", fontsize=40)
        pix = pagina.get_pixmap(dpi=36, colorspace=pymupdf.csGRAY)
        return sum(1 for v in pix.samples if v < 200) > 10


def fuente_capitales_incluida() -> Path | None:
    """Fuente de capitales ornamentales que acompaña a PyLore (licencia libre), si está instalada."""
    from .. import rutas

    for nombre in ("EBGaramond-Initials.otf", "EBGaramond-Initials.ttf"):
        ruta = rutas.recurso("recursos", "fuentes", nombre)
        if ruta.is_file():
            return ruta
    return None


def _dibujar_capital(pagina: pymupdf.Page, c: Capital, letra: str) -> str:
    """Dibuja la capital con la mejor fuente disponible. Devuelve cuál ha usado (para el registro)."""
    cap = pymupdf.Rect(c.bbox)
    base = cap.y1 - c.tamano * 0.18
    color = pymupdf.sRGB_to_pdf(c.color)
    candidatas = list(dict.fromkeys((letra.upper(), _sin_tilde(letra.upper()))))
    fuentes = [f for f in (c.archivo_fuente, str(fuente_capitales_incluida() or "")) if f and Path(f).is_file()]
    for archivo in fuentes:
        for candidata in candidatas:
            if candidata and _tiene_dibujo(archivo, candidata):
                nombre = "cap" + str(abs(hash(archivo)) % 100000)
                if nombre not in {f[4] for f in pagina.get_fonts()}:
                    pagina.insert_font(fontname=nombre, fontfile=archivo)
                pagina.insert_text((cap.x0, base), candidata, fontname=nombre, fontsize=c.tamano, color=color)
                return Path(archivo).name
    _capital_enmarcada(pagina, cap, letra.upper(), color)
    return "enmarcada"


def _capital_enmarcada(pagina: pymupdf.Page, cap: pymupdf.Rect, letra: str, color: tuple) -> None:
    """Para letras sin dibujo ornamental: la letra en serif negrita centrada en un recuadro con
    doble filete, del tamaño de la capital original, para que no desentone con las decoradas."""
    lado = min(cap.width, cap.height)
    caja = pymupdf.Rect(cap.x0, cap.y1 - lado, cap.x0 + lado, cap.y1)
    pagina.draw_rect(caja, color=color, width=1.2)
    pagina.draw_rect(caja + (2.2, 2.2, -2.2, -2.2), color=color, width=0.5)
    archivo = None
    try:
        from babeldoc.assets.assets import get_font_and_metadata

        archivo = str(get_font_and_metadata("NotoSerif-Bold.ttf")[0])
    except Exception:  # noqa: BLE001
        pass
    tamano = lado * 0.72
    if archivo:
        if "capserif" not in {f[4] for f in pagina.get_fonts()}:
            pagina.insert_font(fontname="capserif", fontfile=archivo)
        ancho = pymupdf.Font(fontfile=archivo).text_length(letra, fontsize=tamano)
        nombre = "capserif"
    else:
        ancho, nombre = pymupdf.get_text_length(letra, fontname="tibo", fontsize=tamano), "tibo"
    x = caja.x0 + (caja.width - ancho) / 2
    y = caja.y1 - (caja.height - tamano * 0.72) / 2
    pagina.insert_text((x, y), letra, fontname=nombre, fontsize=tamano, color=color)


def restaurar(pdf_traducido: Path, capitales_por_indice: dict[int, list[Capital]], traducciones: dict[str, str]) -> int:
    """Dibuja cada capital traducida y su párrafo en el PDF traducido. `capitales_por_indice` indica,
    por índice de página del PDF traducido (0-based), qué capitales le corresponden. Si falta la
    traducción de un párrafo se compone el original (nunca se deja el hueco vacío)."""
    if not capitales_por_indice:
        return 0
    carpeta, css = _fuentes_serif()
    hechas = 0
    with pymupdf.open(pdf_traducido) as doc:
        for indice, capitales in capitales_por_indice.items():
            if indice >= doc.page_count:
                continue
            # Tamaño al que BabelDOC ha compuesto el texto normal de esa página: el párrafo con capital
            # usa el mismo para no desentonar (suele ser algo menor que el original).
            tamanos = [s["size"] for b in doc[indice].get_text("dict")["blocks"] for ln in b.get("lines", [])
                       for s in ln["spans"] if len(s["text"].strip()) > 3]
            tamano_pagina = statistics.median(tamanos) if tamanos else None
            for c in capitales:
                try:
                    _restaurar_una(doc[indice], c, traducciones.get(c.clave) or c.original, carpeta, css, tamano_pagina)
                    hechas += 1
                except Exception:  # noqa: BLE001 - una capital que falla no estropea la página
                    log.exception("No se pudo componer la capital de la página %d", c.pagina)
        if hechas:
            temporal = pdf_traducido.with_suffix(".capitales.pdf")
            doc.save(temporal, garbage=3, deflate=True)
    if hechas:
        temporal.replace(pdf_traducido)
    return hechas


def _restaurar_una(pagina: pymupdf.Page, c: Capital, traduccion: str, carpeta: Path | None, css: str,
                   tamano_pagina: float | None = None) -> None:
    letra, resto = _primera_letra(traduccion)
    _dibujar_capital(pagina, c, letra or c.letra)
    cap, zona = pymupdf.Rect(c.bbox), pymupdf.Rect(c.texto)
    # Texto: primero a la derecha de la capital y después a todo el ancho por debajo. Se deja crecer
    # algo hacia abajo (el castellano ocupa más) y, si aun así no cabe, se reduce un poco la letra.
    derecha = pymupdf.Rect(cap.x1 + 3, zona.y0, zona.x1, cap.y1 + 1)
    abajo = pymupdf.Rect(zona.x0, cap.y1 + 1, zona.x1, zona.y1 + c.tamano_texto * 0.6)
    tamano = min(c.tamano_texto, tamano_pagina or c.tamano_texto)
    while tamano > c.tamano_texto * REDUCCION_MAXIMA and not _cabe(_html_parrafo(resto, tamano, c.color_texto, css), [derecha, abajo], carpeta):
        tamano -= 0.25
    _dibujar_texto(pagina, _html_parrafo(resto, tamano, c.color_texto, css), [derecha, abajo], carpeta)
