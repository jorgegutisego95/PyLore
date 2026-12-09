"""Libro electrónico (EPUB 3) a partir del PDF traducido, para leerlo en el móvil o en un lector.

El PDF conserva la maquetación; el EPUB, en cambio, es texto que se adapta a la pantalla. Se hace
en local con PyMuPDF y la biblioteca estándar (sin gastar cuota):

- Una sección por página, con su número, en orden de lectura (columnas incluidas).
- Los títulos (letra claramente mayor que la del texto) pasan a ser encabezados y forman el índice.
- Se quitan las cabeceras y pies que se repiten en casi todas las páginas («Página 4»,
  «EDICIÓN DE KICKSTARTER…») y se unen las palabras partidas con guion al final de línea.
- Las cursivas y negritas se mantienen.
"""

from __future__ import annotations

import html
import re
import statistics
import uuid
import zipfile
from collections import Counter
from pathlib import Path

MARGEN_CABECERA = 0.07  # franja superior e inferior (proporción de la página) donde viven cabeceras y pies
_RE_NUMEROS = re.compile(r"\d+")


def _clave_repetida(texto: str) -> str:
    return _RE_NUMEROS.sub("#", texto.strip().lower())


def _bloques(pagina) -> list[dict]:
    salida = []
    alto = pagina.rect.height
    for b in pagina.get_text("dict", sort=True)["blocks"]:
        if b.get("type") != 0:
            continue
        lineas = []
        for ln in b["lines"]:
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if spans:
                lineas.append(spans)
        if not lineas:
            continue
        texto = " ".join("".join(s["text"] for s in ln) for ln in lineas).strip()
        if len(texto) <= 1 and not texto.isalnum():
            continue  # guiones sueltos añadidos al reparar palabras partidas, viñetas…
        tamanos = [s["size"] for ln in lineas for s in ln]
        y0, y1 = b["bbox"][1], b["bbox"][3]
        salida.append({"lineas": lineas, "texto": texto, "tamano": statistics.median(tamanos),
                       "borde": y1 < alto * MARGEN_CABECERA or y0 > alto * (1 - MARGEN_CABECERA)})
    return salida


_RE_PRIVADO = re.compile("[\ue000-\uf8ff]")  # glifos decorativos de uso privado (sin significado como texto)
_RE_PALABRA = re.compile(r"[^\W\d_]+")


def _vocabulario(paginas: list[list[dict]]) -> set[str]:
    """Palabras que aparecen enteras en mitad de una línea: sirven para saber si dos trozos partidos
    al final de una línea («s» / «angre») son una sola palabra («sangre»)."""
    voc: set[str] = set()
    for bloques in paginas:
        for b in bloques:
            for ln in b["lineas"]:
                palabras = _RE_PALABRA.findall("".join(s["text"] for s in ln))
                voc.update(w.lower() for w in palabras[1:-1])
    return voc


def _a_html(lineas: list[list[dict]], voc: set[str]) -> str:
    partes: list[str] = []
    for i, ln in enumerate(lineas):
        for k, s in enumerate(ln):
            t = html.escape(_RE_PRIVADO.sub("", s["text"]))
            if k and s["bbox"][0] - ln[k - 1]["bbox"][2] > s["size"] * 0.25 and not (ln[k - 1]["text"][-1:].isspace() or s["text"][:1].isspace()):
                partes.append(" ")  # otra celda u otra columna en la misma línea
            if s["flags"] & 2:
                t = f"<i>{t}</i>"
            if s["flags"] & 16:
                t = f"<b>{t}</b>"
            partes.append(t)
        if i + 1 < len(lineas):
            fin = "".join(s["text"] for s in ln)
            sigue = "".join(s["text"] for s in lineas[i + 1]).lstrip()
            a = _RE_PALABRA.findall(fin.rstrip("-\u00ad"))
            b = _RE_PALABRA.findall(sigue)
            partida = (a and b and not fin[-1:].isspace() and sigue[:1].islower()
                       and (fin.rstrip().endswith(("-", "\u00ad")) or (a[-1] + b[0]).lower() in voc))
            if partida and fin.rstrip().endswith(("-", "\u00ad")):
                partes[-1] = re.sub(r"[-\u00ad](</[ib]>)?$", r"\1", partes[-1])
            partes.append("" if partida else " ")
    texto = "".join(partes).replace("</i><i>", "").replace("</b><b>", "")
    return re.sub(r"\s+", " ", texto).strip()


def crear_epub(pdf: Path, destino: Path, titulo: str, idioma: str = "es") -> Path:
    """Escribe `destino` (.epub) con el texto del PDF traducido y lo devuelve."""
    import pymupdf

    with pymupdf.open(pdf) as doc:
        paginas = [_bloques(p) for p in doc]
    # Cabeceras y pies repetidos (con el número de página cambiado) en al menos un tercio de las páginas.
    veces = Counter(_clave_repetida(b["texto"]) for bs in paginas for b in {id(x): x for x in bs if x["borde"]}.values())
    repetidos = {k for k, n in veces.items() if n >= max(3, len(paginas) / 3)}
    voc = _vocabulario(paginas)
    cuerpo = [b["tamano"] for bs in paginas for b in bs if len(b["texto"]) > 80]
    normal = statistics.median(cuerpo) if cuerpo else 10.0

    secciones: list[tuple[str, str, list[str]]] = []  # (archivo, título de la sección, html)
    for n, bloques in enumerate(paginas, 1):
        trozos: list[str] = []
        titulos: list[str] = []
        for b in bloques:
            if b["borde"] and _clave_repetida(b["texto"]) in repetidos:
                continue
            contenido = _a_html(b["lineas"], voc)
            if not contenido:
                continue
            if b["tamano"] >= normal * 1.3 and len(b["texto"]) < 120:
                titulos.append(re.sub(r"<[^>]+>", "", contenido))
                trozos.append(f"<h2>{contenido}</h2>")
            else:
                trozos.append(f"<p>{contenido}</p>")
        if trozos:
            secciones.append((f"p{n:04d}.xhtml", titulos[0] if titulos else "", [f'<p class="pagina">{n}</p>', *trozos]))

    ident = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, str(pdf.resolve()))}"
    t = html.escape(titulo)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(".tmp")
    with zipfile.ZipFile(temporal, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/libro.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
                   compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/estilo.css",
                   "body{font-family:serif;line-height:1.45;margin:0 4%}h2{font-size:1.25em;margin:1.2em 0 .5em}"
                   "p{margin:0 0 .6em;text-align:justify}p.pagina{text-align:center;color:#888;font-size:.75em;margin:2em 0 1em}",
                   compress_type=zipfile.ZIP_DEFLATED)
        for archivo, _titulo, trozos in secciones:
            z.writestr(f"OEBPS/{archivo}",
                       f'<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" lang="{idioma}" xml:lang="{idioma}">'
                       f'<head><meta charset="UTF-8"/><title>{t}</title><link rel="stylesheet" href="estilo.css"/></head><body>'
                       + "\n".join(trozos) + "</body></html>", compress_type=zipfile.ZIP_DEFLATED)
        indice = [(a, ti) for a, ti, _ in secciones if ti] or [(secciones[0][0], titulo)] if secciones else []
        z.writestr("OEBPS/indice.xhtml",
                   f'<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" '
                   f'xmlns:epub="http://www.idpf.org/2007/ops" lang="{idioma}" xml:lang="{idioma}"><head><meta charset="UTF-8"/><title>{t}</title></head>'
                   f'<body><nav epub:type="toc" id="toc"><h1>{t}</h1><ol>'
                   + "".join(f'<li><a href="{a}">{html.escape(ti)}</a></li>' for a, ti in indice)
                   + "</ol></nav></body></html>", compress_type=zipfile.ZIP_DEFLATED)
        manifiesto = "".join(f'<item id="s{i}" href="{a}" media-type="application/xhtml+xml"/>' for i, (a, _, _) in enumerate(secciones))
        orden = "".join(f'<itemref idref="s{i}"/>' for i in range(len(secciones)))
        z.writestr("OEBPS/libro.opf",
                   f'<?xml version="1.0" encoding="UTF-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                   f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">{ident}</dc:identifier>'
                   f'<dc:title>{t}</dc:title><dc:language>{idioma}</dc:language>'
                   f'<meta property="dcterms:modified">{_fecha(pdf)}</meta></metadata>'
                   f'<manifest><item id="indice" href="indice.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                   f'<item id="css" href="estilo.css" media-type="text/css"/>{manifiesto}</manifest>'
                   f'<spine>{orden}</spine></package>', compress_type=zipfile.ZIP_DEFLATED)
    temporal.replace(destino)
    return destino


def _fecha(pdf: Path) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(pdf.stat().st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
