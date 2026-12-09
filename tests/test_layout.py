"""Maquetación: guion en las palabras que BabelDOC parte al final de línea y composición del PDF
parcial/final con las páginas traducidas.
"""

from __future__ import annotations

import pymupdf
import pytest

from pylore.engine import layout
from pylore.engine import layout as gm

# ─── guiones ───────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def pdf_partido(tmp_path):
    """Párrafo «a lo BabelDOC»: Noto Serif, líneas con espacio final salvo las cortadas a mitad de palabra."""
    archivo = gm._archivo_fuente("Noto Serif Regular")
    if archivo is None:
        pytest.skip("Sin la letra Noto Serif de BabelDOC en caché")
    lineas = ["La reina guarda su secreto en el palacio de ", "su propia familia, y la gente del reino no s",
              "u verdad. Aquí la reina espera a que los per", "sonajes despierten. Las estatuas ",
              "durante la noche lloran en silencio por la reina "]
    ruta = tmp_path / "partido.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=200)
    p.insert_font(fontname="noto", fontfile=archivo)
    escritor = pymupdf.TextWriter(p.rect)
    fuente = pymupdf.Font(fontfile=archivo)
    for i, linea in enumerate(lineas):
        escritor.append((20, 30 + i * 11), linea, font=fuente, fontsize=8)
    escritor.write_text(p)
    doc.save(ruta)
    return ruta


def test_detecta_solo_las_palabras_partidas(pdf_partido):
    with pymupdf.open(pdf_partido) as d:
        palabras = [c["palabra"] for c in gm.cortes(d[0])]
    assert palabras == ["s|u", "per|sonajes"]  # «estatuas|durante» es un salto normal


def test_pone_el_guion_una_sola_vez(pdf_partido):
    assert gm.reparar(pdf_partido) == 2
    assert gm.reparar(pdf_partido) == 0  # al reanudar no se repite
    with pymupdf.open(pdf_partido) as d:
        assert d[0].get_text().count("-") == 2


def test_es_corte():
    voc = {"su", "las", "estatuas", "durante", "of", "the"}
    assert gm._es_corte("s", "u", voc) and gm._es_corte("aq", "uí", voc)
    assert not gm._es_corte("estatuas", "durante", voc) and not gm._es_corte("of", "the", voc)



# ─── composicion ───────────────────────────────────────────────────────────────────────────────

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
    layout.componer_mono(original, {2: (tramo_a, 0), 3: (tramo_a, 1)}, destino)
    assert _textos(destino) == ["uno", "DOS", "TRES", "cuatro"]
    with pymupdf.open(destino) as d:
        assert [e[1] for e in d.get_toc()] == ["Capítulo", "Final"]


def test_concatenar_y_dividir(fabrica_pdf, tmp_path):
    a, b = fabrica_pdf("a.pdf", ["1", "2"]), fabrica_pdf("b.pdf", ["3"])
    layout.concatenar([a, b], tmp_path / "todo.pdf")
    assert _textos(tmp_path / "todo.pdf") == ["1", "2", "3"]
    assert layout.dividir_en_tramos([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
    assert layout.dividir_en_tramos([1, 2, 3], 0) == [[1, 2, 3]]
