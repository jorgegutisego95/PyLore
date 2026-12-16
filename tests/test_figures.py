"""Texto de mapas, portadas e ilustraciones: se deja como en el original (BabelDOC lo descolocaba)."""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from pylore.engine import figures, layout


def _imagen(ancho: int = 200, alto: int = 260) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, ancho, alto), False)
    pix.set_rect(pix.irect, (200, 180, 140))
    return pix


def _pagina(doc: pymupdf.Document, textos: list[tuple[float, float, str]], imagen: pymupdf.Rect | None) -> pymupdf.Page:
    p = doc.new_page(width=400, height=520)
    if imagen is not None:
        p.insert_image(imagen, pixmap=_imagen())
    for x, y, t in textos:
        p.insert_text((x, y), t, fontsize=9)
    return p


MAPA = [(60, 80, "Lostport"), (61, 81, "Lostport"), (120, 150, "Hoban's Haven"), (200, 220, "Crusty Pangolin"),
        (250, 300, "The Sereneco"), (300, 460, "N")]
PROSA = [(40, 60 + 14 * i, "The tower gets its name from its strange behavior and never stays the same") for i in range(20)]


def test_regiones_de_un_mapa_y_de_una_portada():
    doc = pymupdf.open()
    mapa = _pagina(doc, MAPA, pymupdf.Rect(0, 0, 400, 520))
    cajas = figures.regiones(mapa)
    assert len(cajas) == 5  # «Lostport» y su sombra se juntan en una sola zona
    portada = _pagina(doc, [(60, 100, "Let's Be Bad Guys"), (60, 480, "A nautical 0-level adventure")], pymupdf.Rect(0, 0, 400, 520))
    assert figures.regiones(portada) == []  # sin ser la primera página, dos líneas no son un mapa
    assert len(figures.regiones(portada, portada=True)) == 2


def test_no_se_protege_texto_normal():
    doc = pymupdf.open()
    # Texto corrido sobre un fondo de pergamino que ocupa toda la página: se traduce.
    assert figures.regiones(_pagina(doc, PROSA, pymupdf.Rect(0, 0, 400, 520))) == []
    assert figures.regiones(_pagina(doc, PROSA, pymupdf.Rect(0, 0, 400, 520)), portada=True) == []  # demasiadas palabras
    # Rótulos sin imagen grande debajo (una tabla, una ficha): se traducen.
    assert figures.regiones(_pagina(doc, MAPA, pymupdf.Rect(0, 0, 100, 100))) == []
    assert figures.regiones(_pagina(doc, MAPA, None)) == []
    # Un mapa pequeño en una página con mucho texto: no se toca (mejor traducir de más que de menos).
    assert figures.regiones(_pagina(doc, MAPA + PROSA, pymupdf.Rect(0, 0, 400, 300))) == []


def test_preparar_y_restaurar(tmp_path: Path):
    original = tmp_path / "o.pdf"
    doc = pymupdf.open()
    _pagina(doc, [(60, 100, "Pirates"), (60, 480, "A nautical adventure")], pymupdf.Rect(0, 0, 400, 520))
    _pagina(doc, PROSA, None)
    _pagina(doc, MAPA, pymupdf.Rect(0, 0, 400, 520))
    doc.save(original)
    copia = tmp_path / "f.pdf"
    protegidas = figures.preparar(original, copia, [1, 2, 3])
    assert sorted(protegidas) == [1, 3]
    with pymupdf.open(copia) as d:
        assert d[0].get_text().strip() == "" and d[2].get_text().strip() == ""  # BabelDOC no los verá
        assert "strange behavior" in d[1].get_text()
    figures.guardar(protegidas, tmp_path / "f.json")
    assert figures.cargar(tmp_path / "f.json") == protegidas
    assert figures.cargar(tmp_path / "no-existe.json") == {}

    # El «traducido» de BabelDOC: sin el texto protegido. Tras restaurar, el texto es el del original.
    mono = tmp_path / "m.pdf"
    with pymupdf.open(copia) as d:
        d.save(mono)
    assert figures.restaurar(mono, original, [1, 2, 3], protegidas) == 2
    with pymupdf.open(mono) as m, pymupdf.open(original) as o:
        for i in (0, 2):
            assert sorted(m[i].get_text().split()) == sorted(o[i].get_text().split())
    assert figures.restaurar(mono, original, [1, 2, 3], {}) == 0
    assert figures.preparar(original, tmp_path / "nada.pdf", [2]) == {} and not (tmp_path / "nada.pdf").exists()


def test_dentro_de_una_zona_protegida():
    cajas = [[10, 10, 100, 30]]
    assert figures.dentro(pymupdf.Rect(20, 12, 60, 28), cajas)
    assert not figures.dentro(pymupdf.Rect(200, 200, 260, 220), cajas)
    assert len(figures._unir([pymupdf.Rect(0, 0, 10, 10), pymupdf.Rect(5, 5, 20, 20), pymupdf.Rect(50, 50, 60, 60)])) == 2


def test_lineas_del_mapa_siguen_legibles(tmp_path: Path):
    """La capa que se pega es la del original: mismas palabras, mismo sitio."""
    doc = pymupdf.open()
    p = _pagina(doc, MAPA, pymupdf.Rect(0, 0, 400, 520))
    lineas = [layout._texto(ln).strip() for b in layout._lineas(p) for ln in b]
    assert "Hoban's Haven" in lineas


def test_las_zonas_se_buscan_en_el_original(tmp_path: Path):
    """Ruins Death Binder, págs. 2, 11 y 17: sin el texto de sus tablas (que PyLore ya ha quitado para
    componerlas aparte), una página de reglas con ilustración de fondo parecía un mapa y su texto se
    quedaba en inglés. Las zonas se buscan en el PDF original."""
    original, sin_tablas = tmp_path / "o.pdf", tmp_path / "t.pdf"
    for ruta, textos in ((original, MAPA + PROSA), (sin_tablas, MAPA)):
        doc = pymupdf.open()
        _pagina(doc, textos, pymupdf.Rect(0, 0, 400, 520))
        doc.save(ruta)
    assert figures.preparar(sin_tablas, tmp_path / "a.pdf", [1])  # mirando solo lo que queda, parece un mapa
    assert figures.preparar(sin_tablas, tmp_path / "b.pdf", [1], original=original) == {}


def test_numero_en_circulo_se_deja_como_en_el_original(tmp_path):
    """«① Discard Area»: BabelDOC pegaba el número al título («1Área de descarte») y componía el párrafo
    desde el círculo, tapándolo. El número no se le pasa y luego se repone tal cual."""
    original = tmp_path / "o.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.draw_circle((36, 56.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
    p.insert_text((33.5, 60), "1", fontname="tiro", fontsize=8, color=(1, 1, 1))
    p.insert_text((48, 60), "Discard Area", fontname="tibo", fontsize=9)
    p.insert_text((48, 200), "1", fontname="tiro", fontsize=9)  # un «1» suelto, sin círculo: es texto normal
    doc.save(original)
    zonas = figures.numeros_en_insignias(pymupdf.open(original)[0])
    assert len(zonas) == 1 and zonas[0].contains(pymupdf.Point(36, 56.5))
    protegidas = figures.preparar(original, tmp_path / "p.pdf", [1], original)
    with pymupdf.open(tmp_path / "p.pdf") as d:
        palabras = [w[4] for w in d[0].get_text("words")]
    assert palabras.count("1") == 1 and "Discard" in palabras  # el del círculo, fuera; el título y el suelto, no
    mono = tmp_path / "m.pdf"
    (tmp_path / "p.pdf").replace(mono)
    figures.restaurar(mono, original, [1], protegidas)
    with pymupdf.open(mono) as d:
        assert [w[4] for w in d[0].get_text("words")].count("1") == 2


def test_al_reponer_una_zona_no_entra_el_texto_del_resto_de_la_pagina(tmp_path):
    """Pegar el original recortado metía el texto de toda la página: no se veía, pero se extraía, y el
    rescate lo tomaba por párrafos sin traducir y escribía su traducción encima de la de BabelDOC."""
    original, mono = tmp_path / "o.pdf", tmp_path / "m.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.insert_text((50, 60), "Lostport", fontsize=9)
    p.insert_text((50, 300), "Make decisions that will change the narrative of the ending.", fontsize=9)
    doc.save(original)
    doc = pymupdf.open()
    doc.new_page(width=400, height=400).insert_text((50, 300), "Toma decisiones que cambiarán el final.", fontsize=9)
    doc.save(mono)
    figures.restaurar(mono, original, [1], {1: [[40, 45, 120, 70]]})
    with pymupdf.open(mono) as d:  # se lee como el rescate: sin descartar lo que queda fuera del recorte
        texto = " ".join(layout._texto(ln) for b in layout._lineas(d[0]) for ln in b)
    assert "Lostport" in texto and "cambiarán" in texto
    assert "narrative" not in texto


def test_un_numero_en_circulo_dentro_de_una_frase_no_se_protege(tmp_path):
    """«give the player ① Trophies»: es un icono dentro del texto (lo compone el paso de iconos con la frase
    traducida); protegerlo como llamada de leyenda dejaba a BabelDOC el párrafo con el hueco y se pisaba."""
    ruta = tmp_path / "o.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.insert_text((40, 100), "Leaders give the player      Trophies as rewards.", fontname="tiro", fontsize=9)
    x = 40 + pymupdf.get_text_length("Leaders give the player ", "tiro", 9) + 4
    p.draw_circle((x, 97), 4, color=None, fill=(0.9, 0.14, 0.13))
    p.insert_text((x - 2, 100), "1", fontname="tiro", fontsize=6, color=(1, 1, 1))
    p.draw_circle((36, 56.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))  # y una llamada de leyenda normal
    p.insert_text((33.5, 60), "2", fontname="tiro", fontsize=8, color=(1, 1, 1))
    p.insert_text((48, 60), "Discard Area", fontname="tibo", fontsize=9)
    doc.save(ruta)
    zonas = figures.numeros_en_insignias(pymupdf.open(ruta)[0])
    assert len(zonas) == 1 and zonas[0].contains(pymupdf.Point(36, 56.5))


def test_al_reponer_una_zona_no_se_copia_lo_de_fuera(tmp_path):
    """Cada zona repuesta pegaba la página original entera, recortada: fuera del recorte no se veía, pero
    llevaba todas sus imágenes y dibujos (Ruins, págs. 5 a 7: unas 1900 imágenes por página, un 15 % más
    de peso). Solo se pega lo que toca la zona: la imagen de fondo que pasa por ella sí, lo demás no."""
    original, mono = tmp_path / "o.pdf", tmp_path / "m.pdf"

    def pagina(doc: pymupdf.Document, texto: str | None) -> None:
        fondo = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        fondo.set_rect(fondo.irect, (200, 190, 160))
        suelta = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
        suelta.set_rect(suelta.irect, (0, 0, 200))
        p = doc.new_page(width=400, height=400)
        p.insert_image(p.rect, pixmap=fondo)
        p.insert_image(pymupdf.Rect(300, 300, 320, 320), pixmap=suelta)  # lejos de la zona
        p.draw_rect(pymupdf.Rect(300, 50, 340, 90), color=None, fill=(0.2, 0.5, 0.2))  # lejos de la zona
        sombra = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
        sombra.set_rect(sombra.irect, (90, 90, 90))  # otra imagen: MuPDF identifica las imágenes por su contenido
        grupo = pymupdf.open()  # un dibujo agrupado con su imagen dentro («Fm0» de InDesign), lejos de la zona
        grupo.new_page(width=60, height=60).insert_image(pymupdf.Rect(10, 10, 50, 50), pixmap=sombra)
        p.show_pdf_page(pymupdf.Rect(300, 150, 360, 210), grupo, 0)
        if texto:
            p.insert_text((50, 60), texto, fontsize=9)

    doc = pymupdf.open()
    pagina(doc, "Lostport")
    doc.save(original)
    doc = pymupdf.open()
    pagina(doc, None)  # lo que deja BabelDOC: el fondo, la imagen y el dibujo, sin el texto protegido
    doc.save(mono)
    figures.restaurar(mono, original, [1], {1: [[40, 45, 120, 70]]})
    with pymupdf.open(mono) as d:
        imagenes = [pymupdf.Rect(i["bbox"]) for i in d[0].get_image_info()]
        dibujos = [x["rect"] for x in d[0].get_drawings() if x["rect"].x0 >= 299]
        assert "Lostport" in d[0].get_text()
    assert len([r for r in imagenes if r.x0 == 300]) == 1  # la de BabelDOC, sin otra copia invisible
    assert len([r for r in imagenes if 300 < r.x0 < 360 and 150 < r.y0 < 210]) == 1  # la del dibujo agrupado, igual
    assert len(dibujos) == 1
    # El dibujo agrupado que no toca la zona se quita entero: en InDesign llevan sombras y transparencias
    # como imágenes incrustadas, sin nombre propio, que no se pueden quitar una a una.
    with pymupdf.open(original) as o, figures._solo_zona(o, 1, pymupdf.Rect(40, 45, 120, 70)) as z:
        llamadas = b"".join(z.xref_stream(x) for x in z[0].get_contents())
        assert len(re.findall(rb"/\S+\s+Do\b", llamadas)) == 1  # solo el fondo, que pasa por la zona
        assert "Lostport" in z[0].get_text()
