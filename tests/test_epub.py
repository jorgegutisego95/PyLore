"""EPUB: estructura válida (lo esencial de epubcheck, sin Java) y contenido fiel al PDF traducido."""

from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pymupdf
import pytest

from pylore import epub

NS = {"opf": "http://www.idpf.org/2007/opf", "x": "http://www.w3.org/1999/xhtml", "c": "urn:oasis:names:tc:opendocument:xmlns:container",
      "dc": "http://purl.org/dc/elements/1.1/", "ncx": "http://www.daisy.org/z3986/2005/ncx/"}
EPUB_NS = "{http://www.idpf.org/2007/ops}type"


# ─── Validador ────────────────────────────────────────────────────────────────────────────────
def validar(ruta: Path) -> dict:
    """Comprueba la estructura del EPUB y devuelve sus partes ya leídas. Falla con un mensaje claro."""
    z = zipfile.ZipFile(ruta)
    nombres = z.namelist()
    # 1. mimetype: primero, sin comprimir, sin campo extra y con el texto exacto.
    assert nombres[0] == "mimetype", "mimetype debe ser el primer archivo"
    info = z.getinfo("mimetype")
    assert info.compress_type == zipfile.ZIP_STORED and not info.extra
    assert z.read("mimetype") == b"application/epub+zip"
    assert len(nombres) == len(set(nombres)), "archivos repetidos en el zip"
    # 2. container.xml → OPF.
    contenedor = ET.fromstring(z.read("META-INF/container.xml"))
    opf_ruta = contenedor.find(".//c:rootfile", NS).get("full-path")
    base = posixpath.dirname(opf_ruta)
    opf = ET.fromstring(z.read(opf_ruta))
    assert opf.get("version") == "3.0"
    meta = opf.find("opf:metadata", NS)
    uid = opf.get("unique-identifier")
    assert meta.find(f"dc:identifier[@id='{uid}']", NS) is not None, "falta el identificador único"
    assert (meta.find("dc:title", NS).text or "").strip(), "falta el título"
    assert meta.find("dc:language", NS).text
    modificado = [m for m in meta.findall("opf:meta", NS) if m.get("property") == "dcterms:modified"]
    assert len(modificado) == 1 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", modificado[0].text)
    # 3. Manifiesto: ids únicos, cada archivo existe y cada archivo del zip está declarado.
    items = {i.get("id"): i for i in opf.find("opf:manifest", NS)}
    assert len(items) == len(opf.find("opf:manifest", NS)), "ids repetidos en el manifiesto"
    rutas = {i.get("id"): posixpath.join(base, i.get("href")) for i in items.values()}
    for ident, r in rutas.items():
        assert r in nombres, f"el manifiesto declara {r} y no está en el zip ({ident})"
    declarados = set(rutas.values()) | {"mimetype", "META-INF/container.xml", opf_ruta}
    sobran = [n for n in nombres if n not in declarados]
    assert not sobran, f"archivos sin declarar: {sobran}"
    tipos = {"xhtml": "application/xhtml+xml", "css": "text/css", "jpg": "image/jpeg", "png": "image/png", "ncx": "application/x-dtbncx+xml"}
    for i in items.values():
        assert i.get("media-type") == tipos[i.get("href").rsplit(".", 1)[1]], i.get("href")
    navs = [i for i in items.values() if "nav" in (i.get("properties") or "").split()]
    assert len(navs) == 1, "tiene que haber un único documento de navegación"
    portadas = [i for i in items.values() if "cover-image" in (i.get("properties") or "").split()]
    assert len(portadas) <= 1
    # 4. Spine: idrefs que existen, solo documentos XHTML, sin repetir.
    spine = opf.find("opf:spine", NS)
    refs = [r.get("idref") for r in spine]
    assert refs and len(refs) == len(set(refs))
    for r in refs:
        assert items[r].get("media-type") == "application/xhtml+xml"
    if spine.get("toc"):
        assert items[spine.get("toc")].get("media-type") == "application/x-dtbncx+xml"
    # 5. Cada XHTML es XML válido, con ids únicos, y sus enlaces e imágenes apuntan a algo que existe.
    documentos = {}
    for i in items.values():
        if i.get("media-type") == "application/xhtml+xml":
            r = posixpath.join(base, i.get("href"))
            texto = z.read(r).decode("utf-8")
            try:
                documentos[r] = ET.fromstring(texto.encode("utf-8"))
            except ET.ParseError as exc:
                raise AssertionError(f"{r} no es XML válido: {exc}") from exc
    anclas = {r: {e.get("id") for e in d.iter() if e.get("id")} for r, d in documentos.items()}
    for r, d in documentos.items():
        ids = [e.get("id") for e in d.iter() if e.get("id")]
        assert len(ids) == len(set(ids)), f"ids repetidos en {r}"
        for e in d.iter():
            for atributo in ("href", "src"):
                destino = e.get(atributo)
                if not destino or destino.startswith(("http:", "https:", "mailto:")) or e.tag.endswith("link") and atributo == "href" and destino.endswith(".css"):
                    if destino and destino.endswith(".css"):
                        assert posixpath.normpath(posixpath.join(posixpath.dirname(r), destino)) in nombres
                    continue
                archivo, _, ancla = destino.partition("#")
                completo = posixpath.normpath(posixpath.join(posixpath.dirname(r), archivo)) if archivo else r
                assert completo in nombres, f"{r} enlaza a {destino}, que no existe"
                if ancla:
                    assert ancla in anclas.get(completo, set()), f"{r} enlaza al ancla inexistente {destino}"
    nav = documentos[posixpath.join(base, navs[0].get("href"))]
    tipos_nav = [n.get(EPUB_NS) for n in nav.iter("{http://www.w3.org/1999/xhtml}nav")]
    assert "toc" in tipos_nav, "el nav no tiene índice"
    ncx = [r for r in rutas.values() if r.endswith(".ncx")]
    if ncx:
        ET.fromstring(z.read(ncx[0]))
    return {"zip": z, "opf": opf, "documentos": documentos, "nav": nav, "base": base, "items": items, "refs": refs}


def texto_libro(partes: dict) -> str:
    """El HTML de los capítulos en el orden del spine (sin portada ni índice)."""
    salida = []
    for r in partes["refs"]:
        href = partes["items"][r].get("href")
        if href.startswith("cap"):
            salida.append(partes["zip"].read(posixpath.join(partes["base"], href)).decode("utf-8"))
    return "\n".join(salida)


# ─── PDFs de prueba ───────────────────────────────────────────────────────────────────────────
def _pagina(doc, textos: list[tuple], ancho=612, alto=792):
    """Página con textos [(x, y, texto, tamaño, fuente)]."""
    p = doc.new_page(width=ancho, height=alto)
    for x, y, texto, tamano, *fuente in textos:
        p.insert_text((x, y), texto, fontsize=tamano, fontname=fuente[0] if fuente else "tiro")
    return p


def _imagen_png(ancho=120, alto=90, color=(200, 30, 30)) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, ancho, alto), False)
    pix.set_rect(pix.irect, color)
    return pix.tobytes("png")


@pytest.fixture
def libro(tmp_path):
    """Dos páginas a dos columnas, con título, ilustración, adorno repetido, cabecera repetida,
    capital decorativa, un párrafo que sigue en la otra columna y entrada de índice con puntos."""
    doc = pymupdf.open()
    adorno = _imagen_png(60, 60, (0, 0, 0))
    for n in (1, 2, 3):
        textos = [(250, 30, f"GUÍA DEL JUEZ · Página {n}", 8)]
        if n == 1:
            textos += [(60, 90, "CAPÍTULO UNO", 22, "tibo"),
                       (60, 130, "B", 36, "tibo"),
                       (90, 125, "ienvenidos al mundo de Nehwon, donde", 10),
                       (60, 145, "las espadas cantan y la magia", 10),
                       (330, 125, "sigue en la otra columna hasta el final.", 10),
                       (330, 145, "Introducción ........................ 3", 10),
                       (330, 420, "Las tierras", 15, "tibo"),
                       (330, 450, "Un párrafo normal con letra de cuerpo y punto final.", 10)]
        else:
            textos += [(60, 100, f"Texto corrido de la página {n}, con varias palabras para que cuente como cuerpo del libro.", 10)]
        p = _pagina(doc, textos)
        p.insert_image(pymupdf.Rect(540, 700, 600, 760), stream=adorno)  # adorno en todas las páginas
        if n == 1:
            p.insert_image(pymupdf.Rect(330, 200, 570, 380), stream=_imagen_png(240, 180))  # ilustración
    ruta = tmp_path / "libro-es.pdf"
    doc.save(ruta)
    return ruta


# ─── Pruebas ──────────────────────────────────────────────────────────────────────────────────
def test_estructura_valida(libro, tmp_path):
    destino = epub.crear_epub(libro, tmp_path / "libro.epub", "Guía & <prueba>", "es")
    partes = validar(destino)
    assert partes["opf"].find(".//dc:title", NS).text == "Guía & <prueba>"  # escapado y legible
    portada = [i for i in partes["items"].values() if "cover-image" in (i.get("properties") or "")]
    assert portada and partes["refs"][0] == "portada"
    with pymupdf.open(destino) as d:  # un lector real (MuPDF) lo abre y lo pagina
        assert d.page_count >= 2 and "Nehwon" in "".join(p.get_text() for p in d)


def test_contenido_en_orden_y_limpio(libro, tmp_path):
    partes = validar(epub.crear_epub(libro, tmp_path / "libro.epub", "Guía", "es"))
    html = texto_libro(partes)
    plano = re.sub(r"<[^>]+>", "", html)
    # Título principal y secundario, en el índice y anidados.
    assert re.search(r'<h1 id="t\d+">CAPÍTULO UNO</h1>', html) and re.search(r"<h2[^>]*>Las tierras</h2>", html)
    toc = ET.tostring(partes["nav"], encoding="unicode")
    assert toc.index("CAPÍTULO UNO") < toc.index("Las tierras") and "<ol><li><a" in re.sub(r"ns\d+:|html:", "", toc).replace(" ", "")
    # Capital decorativa de vuelta en su párrafo, que además sigue en la otra columna.
    assert '<span class="capital">B</span>ienvenidos al mundo de Nehwon, donde las espadas cantan y la magia sigue en la otra columna' in html
    # Cabecera repetida y puntos guía fuera; la ilustración sí, el adorno repetido no.
    assert "GUÍA DEL JUEZ" not in plano and "...." not in plano and "Introducción" in plano
    assert html.count("<img") == 1
    imagenes = [n for n in partes["zip"].namelist() if "/img/" in n and "portada" not in n]
    assert len(imagenes) == 1
    # Marcas de página invisibles, en orden, con su lista de páginas en el nav.
    assert [int(n) for n in re.findall(r'role="doc-pagebreak" id="pag(\d+)"', html)] == [1, 2, 3]
    assert any(n.get(EPUB_NS) == "page-list" for n in partes["nav"].iter("{http://www.w3.org/1999/xhtml}nav"))


def test_solo_las_paginas_traducidas_y_portada_de_la_cubierta(libro, tmp_path):
    partes = validar(epub.crear_epub(libro, tmp_path / "libro.epub", "Guía", "es", paginas=[2, 3, 99]))
    html = texto_libro(partes)
    assert "Texto corrido de la página 2" in html and "Bienvenidos" not in html and "ienvenidos" not in html
    assert "portada" in partes["refs"]


def test_orden_por_columnas():
    E = epub.Elemento
    elementos = [E("texto", (330, 100, 560, 140), texto="derecha arriba"), E("texto", (60, 300, 290, 340), texto="izquierda abajo"),
                 E("texto", (60, 100, 290, 140), texto="izquierda arriba"), E("texto", (60, 50, 560, 80), texto="título ancho"),
                 E("texto", (60, 500, 560, 520), texto="pie ancho"), E("texto", (330, 560, 560, 600), texto="derecha final")]
    assert [e.texto for e in epub.ordenar(elementos, 612)] == [
        "título ancho", "izquierda arriba", "izquierda abajo", "derecha arriba", "pie ancho", "derecha final"]


def test_niveles_de_titulo_agrupan_tamanos_parecidos():
    niveles = epub.niveles_de_titulo([20.5, 19.0, 12.0, 11.0, 10.5, 20.5])
    assert niveles == {20.5: 1, 19.0: 1, 12.0: 2, 11.0: 2, 10.5: 2}
    assert epub.niveles_de_titulo([30, 22, 16, 12, 9])[9] == 3  # nunca más de tres niveles


def test_indice_anidado_es_html_valido():
    html = epub._indice_anidado([(1, "A", "c1#a"), (3, "B", "c1#b"), (2, "C", "c1#c"), (1, "D <&>", "c2#d")])
    ET.fromstring(f"<nav>{html}</nav>")  # bien anidado aunque salte de nivel 1 a 3
    assert "D &lt;&amp;&gt;" in html and html.count("<ol>") == 2


def test_continuaciones_de_parrafo():
    assert epub._sigue("las espadas cantan y la magia", "sigue en la otra columna")
    assert epub._sigue("entre los años", "1939 y 1988")
    assert not epub._sigue("Fin del párrafo.", "otro empieza")
    assert not epub._sigue("Un título", "Otro Párrafo")


def test_tabla_html_con_cabecera():
    html = epub._tabla_html([["<b>Tirada</b>", "<b>Resultado</b>"], ["1-3", "Hostil"], ["4-6", ""]])
    ET.fromstring(html)
    assert "<thead><tr><th>Tirada</th><th>Resultado</th></tr></thead>" in html and "<td>4-6</td><td></td>" in html


def test_tablas_del_original_salen_como_tabla(tmp_path):
    """Las tablas que PyLore detecta en el original (aquí, una de tirada sin filetes) salen como
    <table> con el texto traducido de cada celda, no como párrafos sueltos."""
    filas = [("1-3", "Hostile and attacks!"), ("4-6", "Disturbed."), ("7-9", "Neutral."), ("10-12", "Unconcerned.")]
    traducidas = {"Hostile and attacks!": "¡Hostil y ataca!", "Disturbed.": "Molesto.", "Neutral.": "Neutral.", "Unconcerned.": "Indiferente."}
    orig, trad = pymupdf.open(), pymupdf.open()
    for doc, mapa in ((orig, {}), (trad, traducidas)):
        p = doc.new_page(width=612, height=792)
        p.insert_text((37, 100), "Roll d14", fontname="tibo", fontsize=10)
        p.insert_text((82, 100), "Dragon is...", fontname="tibo", fontsize=10)
        for k, (clave, texto) in enumerate(filas):
            p.insert_text((37, 130 + 34 * k), clave, fontsize=10)
            p.insert_text((82, 130 + 34 * k), mapa.get(texto, texto), fontsize=10)
        p.insert_text((37, 400), "A normal paragraph after the table, long enough to be body text of the book.", fontsize=10)
    (tmp_path / "o.pdf").write_bytes(orig.tobytes())
    (tmp_path / "t.pdf").write_bytes(trad.tobytes())
    partes = validar(epub.crear_epub(tmp_path / "t.pdf", tmp_path / "t.epub", "T", "es", original=tmp_path / "o.pdf"))
    html = texto_libro(partes)
    assert html.count("<table>") == 1 and "<th>Roll d14</th>" in html
    assert "<td>1-3</td><td>¡Hostil y ataca!</td>" in html and "<td>10-12</td><td>Indiferente.</td>" in html
    assert "<p>A normal paragraph" in html


def test_caracteres_raros_y_paginas_en_blanco(tmp_path):
    assert epub._limpio("A\x07b \ue123<c> & d") == "Ab &lt;c&gt; &amp; d"
    doc = pymupdf.open()
    _pagina(doc, [(60, 100, "Texto de la primera página.", 10)])
    doc.new_page()  # página en blanco
    (tmp_path / "r.pdf").write_bytes(doc.tobytes())
    partes = validar(epub.crear_epub(tmp_path / "r.pdf", tmp_path / "r.epub", "R", "en"))
    assert "Texto de la primera página." in texto_libro(partes)
    assert partes["opf"].find(".//dc:language", NS).text == "en"


def test_pdf_sin_texto(tmp_path):
    """Un PDF escaneado (sin texto) da un EPUB válido con portada, no un error."""
    doc = pymupdf.open()
    doc.new_page()
    (tmp_path / "v.pdf").write_bytes(doc.tobytes())
    validar(epub.crear_epub(tmp_path / "v.pdf", tmp_path / "v.epub", "Vacío", "es"))


def test_imagenes_cmyk_y_con_transparencia(tmp_path):
    """Las imágenes salen en RGB (los lectores no entienden CMYK) y conservan su transparencia."""
    doc = pymupdf.open()
    p = _pagina(doc, [(60, 60, "Ilustraciones de prueba con texto suficiente para el cuerpo del libro.", 10)])
    cmyk = pymupdf.Pixmap(pymupdf.csCMYK, pymupdf.IRect(0, 0, 200, 150), False)
    cmyk.set_rect(cmyk.irect, (0, 255, 255, 0))
    p.insert_image(pymupdf.Rect(60, 100, 300, 280), pixmap=cmyk)
    rgba = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 150), True)
    rgba.set_rect(rgba.irect, (0, 128, 0, 120))
    p.insert_image(pymupdf.Rect(320, 100, 560, 280), pixmap=rgba)
    (tmp_path / "i.pdf").write_bytes(doc.tobytes())
    partes = validar(epub.crear_epub(tmp_path / "i.pdf", tmp_path / "i.epub", "I", "es"))
    imgs = [n for n in partes["zip"].namelist() if "/img/" in n and "portada" not in n]
    assert len(imgs) == 2
    for n in imgs:
        pix = pymupdf.Pixmap(partes["zip"].read(n))
        assert pix.colorspace.n == 3
        if n.endswith(".png"):
            assert pix.alpha


def test_reproducible(libro, tmp_path):
    """Mismo PDF → mismo identificador y mismo contenido (un lector no lo ve como otro libro)."""
    a = validar(epub.crear_epub(libro, tmp_path / "a.epub", "Guía", "es"))
    b = validar(epub.crear_epub(libro, tmp_path / "b.epub", "Guía", "es"))
    assert a["opf"].find(".//dc:identifier", NS).text == b["opf"].find(".//dc:identifier", NS).text
    assert texto_libro(a) == texto_libro(b)


# ─── Índices ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("entrada, salida", [
    ("Las tierras de Nehwon.4", "Las tierras de Nehwon"),
    ("<b>Capítulo uno:</b> Una visión general de Nehwon.3", "<b>Capítulo uno:</b> Una visión general de Nehwon"),
    ("Agentes y patrones .............. 29 El dado de patrón.31", "Agentes y patrones<br/>El dado de patrón"),
    ("Introducción ........................ 3", "Introducción"),
    ("Lee la sección <i>Juergas</i>.82", "Lee la sección <i>Juergas</i>"),
    # No son entradas de índice: se quedan como están.
    ("Nació en 1939.", "Nació en 1939."),
    ("Fafhrd escribió la versión 2.3 del texto.", "Fafhrd escribió la versión 2.3 del texto."),
    ("Un párrafo largo normal que termina con un número que no es de índice porque es una frase muy larga.4",
     "Un párrafo largo normal que termina con un número que no es de índice porque es una frase muy larga.4"),
])
def test_quitar_guias(entrada, salida):
    assert epub.quitar_guias(entrada) == salida


# ─── Markdown ─────────────────────────────────────────────────────────────────────────────────
def test_markdown_del_libro(libro, tmp_path):
    destino = epub.crear_markdown(libro, tmp_path / "libro-markdown.zip", 'Guía: del "juez"')
    with zipfile.ZipFile(destino) as z:
        nombres = z.namelist()
        md = z.read('Guía_ del _juez_.md').decode("utf-8")
        imagenes = [n for n in nombres if n.startswith("img/")]
        assert len(imagenes) == 1 and f"![]({imagenes[0]})" in md
    assert md.startswith('# Guía: del "juez"\n')
    assert "\n## CAPÍTULO UNO\n" in md and "\n### Las tierras\n" in md
    assert "Bienvenidos al mundo de Nehwon, donde las espadas cantan y la magia sigue en la otra columna" in md
    assert "<!-- página 2 -->" in md and "GUÍA DEL JUEZ" not in md and "...." not in md
    assert "<" not in re.sub(r"<!-- página \d+ -->|<br>", "", md)  # nada de HTML suelto


def test_markdown_escapa_y_convierte_estilos():
    assert epub._md_texto("Un <i>dios</i> y <b>dos</b> | *estrellas* [nota] #1 &amp; más") == \
        r"Un *dios* y **dos** \| \*estrellas\* \[nota\] \#1 & más"
    assert epub._md_texto("<b>Ley </b>y<i> </i>orden") == "**Ley** y orden"
    assert epub._md_texto('<span class="capital">B</span>ienvenidos<br/>sigue') == "Bienvenidos<br>sigue"


def test_markdown_tablas():
    con_cabecera = epub._md_tabla(epub._tabla_html([["<b>Tirada</b>", "<b>Resultado</b>"], ["1-3", "Hostil | malo"], ["4", ""]]))
    assert con_cabecera.splitlines() == ["| Tirada | Resultado |", "|---|---|", r"| 1-3 | Hostil \| malo |", "| 4 |  |"]
    sin_cabecera = epub._md_tabla(epub._tabla_html([["1", "a<br/>b"], ["2"]]))
    assert sin_cabecera.splitlines() == ["|  |  |", "|---|---|", "| 1 | a<br>b |", "| 2 |  |"]
    assert epub._md_tabla("<table></table>") == ""


def test_tipos_del_dialogo_guardar():
    from pylore.launcher import tipos_de_archivo

    assert tipos_de_archivo("libro.EPUB").endswith("(*.epub)")
    assert tipos_de_archivo("PyLore-diagnostico.zip").endswith("(*.zip)")
    assert tipos_de_archivo("manual-es.pdf").endswith("(*.pdf)")
    assert tipos_de_archivo("sin-extension") == "Todos los archivos (*.*)"
