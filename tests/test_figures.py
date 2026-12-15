"""Texto de mapas, portadas e ilustraciones: se deja como en el original (BabelDOC lo descolocaba)."""

from __future__ import annotations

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
