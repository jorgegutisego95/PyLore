"""Iconos dentro del texto: se apartan antes de traducir y se recolocan donde queda su marca."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from pylore.engine import iconos
from pylore.engine.pipeline import zonas_sin_rescate

LINEA = "When you reach certain points (        ) on the track, draw a Skill card."


def _imagen(color: tuple[int, int, int], lado: int = 20) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, lado, lado), False)
    pix.set_rect(pix.irect, color)
    return pix


def _hueco(x: float, y: float) -> pymupdf.Rect:
    """Caja del hueco de espacios de `LINEA` escrita en (x, y) con tiro de 10."""
    antes = pymupdf.get_text_length("When you reach certain points (", "tiro", 10)
    espacios = pymupdf.get_text_length("        ", "tiro", 10)
    return pymupdf.Rect(x + antes + 3, y - 9, x + antes + espacios - 3, y + 1)


def _pdf(ruta: Path, vectorial: bool = False) -> pymupdf.Rect:
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=300)
    p.insert_image(p.rect, pixmap=_imagen((200, 190, 160), 40))  # fondo que no se puede tocar
    p.insert_text((40, 60), LINEA, fontname="tiro", fontsize=10)
    p.insert_text((40, 73), "The player can only acquire one card per point.", fontname="tiro", fontsize=10)
    icono = _hueco(40, 60)
    if vectorial:
        p.draw_circle((icono.tl + icono.br) * 0.5, 4.5, color=(1, 1, 1), fill=(0.9, 0.14, 0.13))
        p.draw_rect(pymupdf.Rect(20, 20, 400, 280), color=(0, 0, 0), width=1)  # marco: no es un icono
    else:
        p.insert_image(icono, pixmap=_imagen((10, 10, 10)))
    p.insert_image(pymupdf.Rect(300, 200, 320, 220), pixmap=_imagen((0, 0, 200)))  # suelto, no está en el texto
    doc.save(ruta)
    return icono


def _imagenes(ruta: Path) -> list[pymupdf.Rect]:
    with pymupdf.open(ruta) as d:
        return [pymupdf.Rect(i["bbox"]) for i in d[0].get_image_info()]


def test_aparta_el_parrafo_y_su_icono_sin_tocar_lo_demas(tmp_path):
    original = tmp_path / "o.pdf"
    icono = _pdf(original)
    parrafos = iconos.preparar(original, original, tmp_path / "p.pdf", [1], tmp_path / "ic")
    assert len(parrafos) == 1
    p = parrafos[0]
    assert "certain points ( ⟦1⟧ ) on the track" in p.original and "acquire one card" in p.original
    assert len(p.iconos) == 1 and (tmp_path / "ic" / p.iconos[0].archivo).exists()
    restantes = _imagenes(tmp_path / "p.pdf")
    assert not any(abs(r.x0 - icono.x0) < 1 and abs(r.y0 - icono.y0) < 1 for r in restantes)  # el icono, fuera
    assert any(r.width > 400 for r in restantes) and any(r.x0 == 300 for r in restantes)  # el fondo y la suelta, no
    with pymupdf.open(tmp_path / "p.pdf") as d:
        assert "certain points" not in d[0].get_text()  # BabelDOC no lo verá


def test_icono_de_trazos(tmp_path):
    """Un icono dibujado (círculo rojo): se quitan sus trazos, pero no el marco de la página."""
    original = tmp_path / "o.pdf"
    _pdf(original, vectorial=True)
    parrafos = iconos.preparar(original, original, tmp_path / "p.pdf", [1], tmp_path / "ic")
    assert len(parrafos) == 1 and parrafos[0].iconos[0].xref == 0
    with pymupdf.open(tmp_path / "p.pdf") as d:
        dibujos = [x["rect"] for x in d[0].get_drawings()]
    assert any(r.width > 300 for r in dibujos) and not any(r.width < 15 for r in dibujos)


def test_una_pagina_con_miles_de_trazos_no_atasca_la_preparacion(tmp_path):
    """Un mapa o una textura dibujados con decenas de miles de trazos pequeños (79 553 en una página de
    un módulo de DCC): buscar los iconos no terminaba y la traducción se quedaba parada sin avisar."""
    import time

    original = tmp_path / "o.pdf"
    _pdf(original, vectorial=True)
    with pymupdf.open(original) as doc:
        trama = doc[0].new_shape()
        for x in range(30, 400, 2):  # puntos de 1 pt separados 1 pt: ninguno toca a otro
            for y in range(150, 290, 2):
                trama.draw_rect(pymupdf.Rect(x, y, x + 1, y + 1))
                trama.finish(fill=(0.4, 0.3, 0.2), color=None)
        trama.commit()
        doc.saveIncr()
    inicio = time.monotonic()
    parrafos = iconos.preparar(original, original, tmp_path / "p.pdf", [1], tmp_path / "ic")
    assert time.monotonic() - inicio < 20
    assert len(parrafos) == 1 and parrafos[0].iconos[0].xref == 0  # el icono de la frase se sigue encontrando


def test_el_icono_va_donde_queda_su_marca(tmp_path):
    original = tmp_path / "o.pdf"
    icono = _pdf(original)
    parrafos = iconos.preparar(original, original, tmp_path / "p.pdf", [1], tmp_path / "ic")
    mono = tmp_path / "m.pdf"
    (tmp_path / "p.pdf").replace(mono)
    trad = {parrafos[0].clave: "Al llegar a ciertos puntos de la pista (⟦1⟧), roba una carta. Solo una carta por punto."}
    assert iconos.restaurar(mono, {0: parrafos}, trad, original, tmp_path / "ic", tmp_path / "f") == 1
    with pymupdf.open(mono) as d:
        texto = d[0].get_text()
        palabras = d[0].get_text("words")
    # Con fuentes en las que el espacio y el espacio duro son el mismo glifo (Times New Roman en Windows,
    # Times en macOS, Liberation Serif en Ubuntu 22.04), MuPDF extrae los espacios como U+00A0.
    assert "ciertos puntos de la pista" in texto.replace("\xa0", " ")
    pista = next(w for w in palabras if w[4].startswith("pista"))
    nuevos = [r for r in _imagenes(mono) if r.width < 30 and r.x0 != 300]
    assert len(nuevos) == 1  # una sola vez, y no en su sitio viejo
    assert nuevos[0].x0 > pista[2] - 1 and abs(nuevos[0].y0 - pista[1]) < 6
    assert not (abs(nuevos[0].x0 - icono.x0) < 1 and abs(nuevos[0].y0 - icono.y0) < 1)


def test_sin_marca_el_icono_vuelve_a_su_sitio(tmp_path):
    original = tmp_path / "o.pdf"
    icono = _pdf(original)
    parrafos = iconos.preparar(original, original, tmp_path / "p.pdf", [1], tmp_path / "ic")
    mono = tmp_path / "m.pdf"
    (tmp_path / "p.pdf").replace(mono)
    iconos.restaurar(mono, {0: parrafos}, {parrafos[0].clave: "Texto traducido sin la marca."}, original, tmp_path / "ic", tmp_path / "f")
    assert any(abs(r.x0 - icono.x0) < 1 and abs(r.y0 - icono.y0) < 1 for r in _imagenes(mono))


def test_si_su_letra_no_se_puede_escribir_el_parrafo_sale_en_noto(tmp_path, monkeypatch):
    """En Windows, una fuente del equipo que MuPDF no sabe escribir en un PDF («substitute font creation
    is not implemented yet») dejaba el párrafo en blanco: se compone con la letra de reserva."""
    from pylore.engine import fonts

    original = tmp_path / "o.pdf"
    _pdf(original)
    parrafos = iconos.preparar(original, original, tmp_path / "p.pdf", [1], tmp_path / "ic")
    mono = tmp_path / "m.pdf"
    (tmp_path / "p.pdf").replace(mono)
    rota = tmp_path / "Rota.ttf"
    rota.write_bytes(pymupdf.Font("tiro").buffer)
    monkeypatch.setattr(fonts, "de_plan", lambda *a: fonts.Familia("Rota", {"regular": rota}))
    dibujar = iconos._dibujar

    def falla_con_la_rota(pagina, html_texto, caja, carpetas):
        if "rota-regular" in html_texto:
            raise RuntimeError("code=6: substitute font creation is not implemented yet")
        dibujar(pagina, html_texto, caja, carpetas)

    monkeypatch.setattr(iconos, "_dibujar", falla_con_la_rota)
    trad = {parrafos[0].clave: "Al llegar a ciertos puntos de la pista (⟦1⟧), roba una carta."}
    assert iconos.restaurar(mono, {0: parrafos}, trad, original, tmp_path / "ic", tmp_path / "f") == 1
    with pymupdf.open(mono) as d:
        assert "ciertos puntos de la pista" in d[0].get_text().replace("\xa0", " ")


def test_marcas_repetidas_o_desconocidas_no_duplican():
    p = iconos.Parrafo(1, 0, (0, 0, 100, 20), "a ⟦1⟧ b", "Times", 10.0, 0, "left",
                       [iconos.Icono(1, 5, (0, 0, 12, 12), "i.png")])
    cuerpo, perdidos = iconos.con_iconos("a ⟦1⟧ b ⟦1⟧ c ⟦7⟧", p)
    assert cuerpo.count("<img") == 1 and not perdidos and "⟦" not in cuerpo
    assert 'height="12.00"' in cuerpo  # 12 puntos caben en una línea de 10 (1,2 veces)
    cuerpo, _ = iconos.con_iconos("a ⟦1⟧", p, tamano=5)
    assert 'height="6.00"' in cuerpo  # más alto que la línea: se reduce a su altura


def test_peticion_y_respuesta(tmp_path):
    p = iconos.Parrafo(3, 1, (0, 0, 100, 20), "points ( ⟦1⟧ ) on", "Times", 10.0, 0, "left", [])
    prompt = iconos.prompt_traduccion([p], "Spanish")
    assert "⟦1⟧" in prompt and '"id": "p3-1"' in prompt
    respuesta = "```json\n" + json.dumps([{"id": "p3-1", "output": "puntos (⟦1⟧) en"}, {"id": "otro", "output": "x"}]) + "\n```"
    assert iconos.leer_traducciones(respuesta, [p]) == {"p3-1": "puntos (⟦1⟧) en"}
    ruta = tmp_path / "icons.json"
    iconos.guardar([p], ruta)
    assert iconos.cargar(ruta) == [p]


def test_el_rescate_no_toca_los_parrafos_con_iconos():
    p = iconos.Parrafo(2, 0, (10, 10, 100, 40), "x", "Times", 10.0, 0, "left", [])
    assert zonas_sin_rescate({}, [], [p]) == {2: [[10, 10, 100, 40]]}
