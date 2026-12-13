"""Utilidades de PDF: páginas, detección de escaneos (OCR) y verificación de la traducción.
"""

from __future__ import annotations

import pymupdf
import pytest

from pylore import pdftools

# ─── pdfutil ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    ("espec", "esperado"),
    [(None, [1, 2, 3, 4, 5]), ("", [1, 2, 3, 4, 5]), ("2", [2]), ("1-2,4", [1, 2, 4]), ("4-", [4, 5]), ("-2", [1, 2]), ("3-99", [3, 4, 5]), (" 1 , 3 ", [1, 3])],
)
def test_analizar_paginas(espec, esperado):
    assert pdftools.analizar_paginas(espec, 5) == esperado


@pytest.mark.parametrize("espec", ["0", "3-1", "abc", "-", "9", "1;2"])
def test_analizar_paginas_invalidas(espec):
    with pytest.raises(ValueError):
        pdftools.analizar_paginas(espec, 5)


def test_compactar_paginas():
    assert pdftools.compactar_paginas([1, 2, 3, 5, 7, 8]) == "1-3,5,7-8"
    assert pdftools.compactar_paginas([6, 12]) == "6,12"
    assert pdftools.compactar_paginas([]) == ""


def test_detectar_idioma():
    assert pdftools.detectar_idioma("The heroes enter the crypt and they will fight the guardian with their swords.") == "en"
    assert pdftools.detectar_idioma("Les héros entrent dans la crypte et ils sont avec le gardien pour la nuit.") == "fr"
    assert pdftools.detectar_idioma("1d20 2d6 +3") == "en"  # sin palabras: valor por defecto


def test_es_pdf_valido(fabrica_pdf, tmp_path):
    assert pdftools.es_pdf_valido(fabrica_pdf("a.pdf", ["hola"]))
    roto = tmp_path / "roto.pdf"
    roto.write_bytes(b"no es un pdf")
    assert not pdftools.es_pdf_valido(roto)
    assert not pdftools.es_pdf_valido(tmp_path / "no_existe.pdf")


def test_la_estimacion_cuenta_la_agrupacion():
    from pathlib import Path

    from pylore import pdftools

    pdf = Path(__file__).resolve().parents[1] / "tests" / "regression" / "sample.pdf"
    sin = pdftools.estimar_peticiones(pdf, [1, 2])["peticiones"]
    con = pdftools.estimar_peticiones(pdf, [1, 2], lotes_por_peticion=8)["peticiones"]
    assert sin > 0
    assert con == min(sin, -(-sin * 2 // 8) + 2) and con <= sin  # medido: 10 págs, 69 lotes → 19 peticiones


def test_familia_tipografica_del_original(fabrica_pdf):
    from pylore import pdftools

    assert pdftools.familia_tipografica(fabrica_pdf("times.pdf", ["Texto con remates."], fuente="tiro"), [1]) == "serif"
    assert pdftools.familia_tipografica(fabrica_pdf("helv.pdf", ["Texto sin remates."], fuente="helv"), [1]) == "sans-serif"



# ─── escaneo ───────────────────────────────────────────────────────────────────────────────────

def _pdf_imagen(ruta):
    doc = pymupdf.open()
    pag = doc.new_page(width=300, height=300)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
    pix.clear_with(200)
    pag.insert_image(pag.rect, pixmap=pix)
    doc.save(ruta)
    return ruta


def test_pdf_escaneado(tmp_path):
    a = pdftools.analizar_escaneo(_pdf_imagen(tmp_path / "scan.pdf"), [1])
    assert a.escaneado and a.paginas_sin_texto == 1


def test_pdf_con_texto(fabrica_pdf):
    pdf = fabrica_pdf("texto.pdf", ["Un párrafo con bastante texto seleccionable para no ser escaneado. " * 3])
    assert not pdftools.analizar_escaneo(pdf, [1]).escaneado


def test_pagina_en_blanco_sin_imagen_no_es_escaneada(fabrica_pdf):
    assert not pdftools.analizar_escaneo(fabrica_pdf("blanco.pdf", [""]), [1]).escaneado



# ─── verificacion ──────────────────────────────────────────────────────────────────────────────

ORIGINAL = (
    "The heroes enter the flooded crypt at dusk. Each character must make a Reflex save or slip on the "
    "wet stones and take 1d6 damage. The ancient guardian wakes when the first torch is lit. "
    "Read aloud: the air smells of salt and old bones, and somewhere below a bell rings three times."
)
TRADUCIDO = (
    "Los héroes entran en la cripta inundada al anochecer. Cada personaje debe hacer una salvación de Reflejos "
    "o resbalar sobre las piedras mojadas y sufrir 1d6 de daño. El antiguo guardián despierta cuando se enciende "
    "la primera antorcha. Leer en voz alta: el aire huele a sal y a huesos viejos, y en algún lugar de abajo una "
    "campana suena tres veces."
)
PARCIAL = (
    "Los héroes entran en la cripta inundada al anochecer. Cada personaje debe hacer una salvación de Reflejos "
    "o resbalar sobre las piedras mojadas y sufrir 1d6 de daño. El antiguo guardián despierta cuando se enciende "
    "la primera antorcha. Read aloud: the air smells of salt and old bones, and somewhere below a bell rings three times."
)


def test_traduccion_completa_ok(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", [TRADUCIDO, TRADUCIDO])
    inf = pdftools.verificar(o, t, None, "en")
    assert inf.estado == "ok"
    assert inf.paginas_comprobadas == 2
    assert inf.sin_traducir_global < 0.05
    assert not inf.sospechosas


def test_detecta_frases_sin_traducir(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL])
    t = fabrica_pdf("t.pdf", [PARCIAL])
    inf = pdftools.verificar(o, t, None, "en")
    assert inf.estado == "avisos"
    pag = inf.sospechosas[0]
    assert pag.sin_traducir > 0.10
    assert any("idioma original" in m for m in pag.motivos)
    assert any("Read aloud" in m for m in pag.muestras_sin_traducir)


def test_pagina_sin_traducir_en_absoluto(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL])
    inf = pdftools.verificar(o, o, None, "en")
    assert inf.sospechosas[0].sin_traducir > 0.9


def test_pagina_vacia_y_truncamiento(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", ["", "Los héroes entran en la cripta."])
    inf = pdftools.verificar(o, t, None, "en")
    motivos = {m.pagina: " ".join(m.motivos) for m in inf.sospechosas}
    assert "vacía" in motivos[1]
    assert "truncamiento" in motivos[2]


def test_marcadores_sin_resolver(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL])
    t = fabrica_pdf("t.pdf", [TRADUCIDO + " {v3} <style id='2'>"])
    inf = pdftools.verificar(o, t, None, "en")
    assert inf.sospechosas[0].marcadores_sueltos == 2


def test_numero_de_paginas_distinto(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", [TRADUCIDO])
    inf = pdftools.verificar(o, t, None, "en")
    assert inf.estado == "error"
    assert any("Falta" in " ".join(m.motivos) for m in inf.sospechosas)


def test_solo_paginas_pedidas_y_serializable(fabrica_pdf):
    o = fabrica_pdf("o.pdf", [ORIGINAL, ORIGINAL, ORIGINAL])
    t = fabrica_pdf("t.pdf", [ORIGINAL, TRADUCIDO, ORIGINAL])
    inf = pdftools.verificar(o, t, [2], "en")
    assert inf.paginas_comprobadas == 1 and inf.estado == "ok"
    d = inf.como_dict()
    assert d["estado"] == "ok" and d["paginas"][0]["sospechosa"] is False


def test_capa_ocr_con_un_tamano_por_pagina():
    """Las líneas de cuerpo reconocidas por el OCR comparten tamaño y ocupan su anchura: BabelDOC las
    junta en párrafos (con un tamaño por línea traducía cada línea suelta)."""
    import pymupdf

    from pylore import pdftools

    doc = pymupdf.open()
    p = doc.new_page(width=400, height=500)
    escala = 2.0
    lineas = [((40, 100), (360, 100), 11.0, "The tower gets its name from its strange behavior."),
              ((40, 113), (300, 113), 12.5, "It never retains the same outward appearance."),
              ((40, 126), (350, 126), 10.0, "When first glimpsed, the judge should roll a d6."),
              ((40, 160), (200, 160), 30.0, "BIG TITLE")]
    cajas = [[(x0 * escala, (y - h) * escala), (x1 * escala, (y - h) * escala), (x1 * escala, y * escala), (x0 * escala, y * escala)]
             for (x0, y), (x1, _), h, _t in lineas]
    pdftools._escribir_capa_ocr(p, cajas, [t for *_r, t in lineas], escala)
    spans = [s for b in p.get_text("dict")["blocks"] for ln in b["lines"] for s in ln["spans"]]
    cuerpo = [s for s in spans if s["text"] != "BIG TITLE"]
    altos = [s["bbox"][3] - s["bbox"][1] for s in cuerpo]
    assert max(altos) - min(altos) < 0.5  # un solo tamaño (de alto) para el cuerpo
    titulo = next(s for s in spans if s["text"] == "BIG TITLE")
    assert titulo["bbox"][3] - titulo["bbox"][1] > max(altos) * 2
    for s, ((x0, _y), (x1, _), _h, _t) in zip(cuerpo, lineas, strict=False):
        assert abs(s["bbox"][0] - x0) < 2 and abs(s["bbox"][2] - x1) < 4  # estirada a su anchura
    assert all(s["flags"] is not None for s in spans) and "strange behavior" in p.get_text()


def test_carpeta_de_modelos_ocr(tmp_path, monkeypatch, carpeta_app):
    """El programa compilado lleva los modelos dentro; si la carpeta del paquete no los trae y no se
    puede escribir (AppImage), se usa la de datos."""
    import types

    import rapidocr

    from pylore import pdftools

    paquete = tmp_path / "rapidocr"
    (paquete / "models").mkdir(parents=True)
    monkeypatch.setattr(rapidocr, "__file__", str(paquete / "__init__.py"))
    (paquete / "models" / "det.onnx").write_bytes(b"x")
    assert pdftools.carpeta_modelos_ocr() == paquete / "models"
    (paquete / "models" / "det.onnx").unlink()
    monkeypatch.setattr(pdftools, "os", types.SimpleNamespace(access=lambda *a: False, W_OK=2), raising=False)
    import os as _os

    monkeypatch.setattr(_os, "access", lambda *a: False)
    propia = pdftools.carpeta_modelos_ocr()
    assert propia.name == "ocr-models" and propia.is_dir() and propia != paquete / "models"
