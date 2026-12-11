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
    _como_babeldoc(doc)
    doc.save(ruta)
    return ruta


def _como_babeldoc(doc: pymupdf.Document) -> None:
    """BabelDOC incrusta la letra como «Noto Serif Regular»; PyMuPDF la llama «NotoSerif-Regular»
    (así distingue PyLore su propio texto compuesto del de BabelDOC)."""
    for xref in range(1, doc.xref_length()):
        for clave in ("BaseFont", "FontName"):
            tipo, valor = doc.xref_get_key(xref, clave)
            if tipo == "name" and "NotoSerif-Regular" in valor:
                doc.xref_set_key(xref, clave, valor.replace("NotoSerif-Regular", "Noto#20Serif#20Regular"))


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


def test_recompone_el_parrafo_partido_una_sola_vez(pdf_partido):
    """El párrafo con palabras partidas a mitad se vuelve a componer entero, sin cortes, y en una
    segunda pasada (al reanudar) no se toca."""
    assert gm.recomponer(pdf_partido) == 1
    assert gm.recomponer(pdf_partido) == 0
    with pymupdf.open(pdf_partido) as d:
        texto = " ".join(d[0].get_text().split())
        tamanos = {round(s["size"], 1) for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]}
        assert gm.cortes(d[0]) == []
    assert "no su verdad" in texto and "personajes despierten" in texto
    assert len(tamanos) == 1  # un solo tamaño para todo el párrafo


def test_marcadores_traducidos_en_su_pagina(fabrica_pdf, tmp_path):
    """Los marcadores salían en inglés. Se traducen y, en el bilingüe (solo las páginas traducidas),
    apuntan a su posición en ese PDF; los de páginas que no están se quitan sin romper los niveles."""
    toc = [[1, "Chapter One", 1], [2, "The Lands", 2], [2, "Languages", 3], [1, "Chapter Two", 4]]
    respuesta = '```json\n[{"id": "0", "output": "Capítulo uno"}, {"id": "1", "output": "Las tierras"}, {"id": "3", "output": "Capítulo dos"}, {"id": "9", "output": "x"}]\n```'
    traducidos = layout.leer_marcadores(respuesta, len(toc))
    assert traducidos == {0: "Capítulo uno", 1: "Las tierras", 3: "Capítulo dos"}
    assert "Chapter One" in layout.prompt_marcadores([e[1] for e in toc], "Spanish")
    nuevo = [[e[0], traducidos.get(i, e[1]), e[2]] for i, e in enumerate(toc)]
    mono = fabrica_pdf("mono.pdf", ["a", "b", "c", "d"])
    layout.poner_marcadores(mono, nuevo)
    with pymupdf.open(mono) as d:
        assert d.get_toc() == [[1, "Capítulo uno", 1], [2, "Las tierras", 2], [2, "Languages", 3], [1, "Capítulo dos", 4]]
    bilingue = fabrica_pdf("bil.pdf", ["b", "c"])  # solo se tradujeron las páginas 2 y 3
    layout.poner_marcadores(bilingue, nuevo, [2, 3])
    with pymupdf.open(bilingue) as d:
        assert d.get_toc() == [[1, "Las tierras", 1], [2, "Languages", 2]]


@pytest.mark.parametrize("alterno, primero", [(False, False), (False, True), (True, False), (True, True)])
def test_componer_bilingue(fabrica_pdf, tmp_path, alterno, primero):
    """El bilingüe se monta con el original y el traducido FINAL (con sus arreglos), solo con las
    páginas traducidas: lado a lado o en páginas alternas, con el original o la traducción delante."""
    import pymupdf

    original = fabrica_pdf("o.pdf", ["one", "two", "three"])
    mono = fabrica_pdf("m.pdf", ["uno", "dos", "tres"])
    destino = tmp_path / "dual.pdf"
    layout.componer_bilingue(original, mono, [1, 3, 7], destino, alterno=alterno, traduccion_primero=primero)
    with pymupdf.open(destino) as d, pymupdf.open(original) as o:
        ancho = o[0].rect.width
        if alterno:
            textos = [p.get_text().strip() for p in d]
            esperado = [["one", "uno"], ["three", "tres"]]
            assert textos == [x for par in esperado for x in (reversed(par) if primero else par)]
        else:
            assert d.page_count == 2 and abs(d[0].rect.width - 2 * ancho) < 0.5
            izquierda = d[1].get_text(clip=pymupdf.Rect(0, 0, ancho, d[1].rect.height)).strip()
            derecha = d[1].get_text(clip=pymupdf.Rect(ancho, 0, 2 * ancho, d[1].rect.height)).strip()
            assert (izquierda, derecha) == (("tres", "three") if primero else ("three", "tres"))
