import pymupdf

from pylore.motor import composicion


def _textos(ruta):
    with pymupdf.open(ruta) as d:
        return [p.get_text().strip() for p in d]


def test_componer_mono_sustituye_solo_las_paginas_traducidas(fabrica_pdf, tmp_path):
    original = fabrica_pdf("o.pdf", ["uno", "dos", "tres", "cuatro"])
    with pymupdf.open(original) as d:
        d.set_toc([[1, "Capítulo", 1], [1, "Final", 4]])
        d.saveIncr()
    tramo_a = fabrica_pdf("a.pdf", ["DOS", "TRES"])
    destino = tmp_path / "parcial.pdf"
    composicion.componer_mono(original, {2: (tramo_a, 0), 3: (tramo_a, 1)}, destino)
    assert _textos(destino) == ["uno", "DOS", "TRES", "cuatro"]
    with pymupdf.open(destino) as d:
        assert [e[1] for e in d.get_toc()] == ["Capítulo", "Final"]


def test_concatenar_y_dividir(fabrica_pdf, tmp_path):
    a, b = fabrica_pdf("a.pdf", ["1", "2"]), fabrica_pdf("b.pdf", ["3"])
    composicion.concatenar([a, b], tmp_path / "todo.pdf")
    assert _textos(tmp_path / "todo.pdf") == ["1", "2", "3"]
    assert composicion.dividir_en_tramos([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
    assert composicion.dividir_en_tramos([1, 2, 3], 0) == [[1, 2, 3]]
