import pymupdf

from pylore import ocr


def _pdf_imagen(ruta):
    doc = pymupdf.open()
    pag = doc.new_page(width=300, height=300)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
    pix.clear_with(200)
    pag.insert_image(pag.rect, pixmap=pix)
    doc.save(ruta)
    return ruta


def test_pdf_escaneado(tmp_path):
    a = ocr.analizar_escaneo(_pdf_imagen(tmp_path / "scan.pdf"), [1])
    assert a.escaneado and a.paginas_sin_texto == 1


def test_pdf_con_texto(fabrica_pdf):
    pdf = fabrica_pdf("texto.pdf", ["Un párrafo con bastante texto seleccionable para no ser escaneado. " * 3])
    assert not ocr.analizar_escaneo(pdf, [1]).escaneado


def test_pagina_en_blanco_sin_imagen_no_es_escaneada(fabrica_pdf):
    assert not ocr.analizar_escaneo(fabrica_pdf("blanco.pdf", [""]), [1]).escaneado
