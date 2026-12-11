"""Listas numeradas que BabelDOC funde en un párrafo: se vuelven a escribir una por línea."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pylore.engine import layout, lists

ELEMENTOS_EN = [
    "Smoky, jagged crystal with a crown-like top (climb DC 10).",
    "Smooth, purple-white marble with a crenellated platform at its apex (climb DC 15).",
    "Rusted iron adorned with sharp, spear-like spires (climb DC 10).",
    "Blue glass topped by silver mirror hung between horn-like spires (climb DC 15).",
]
FUNDIDO_ES = ("1: Cristal ahumado y dentado con una cima en forma de corona (DC 10 para trepar). 2: Mármol liso, "
              "de color blanco purpúreo, con una plataforma almenada en su ápice (DC 15 para trepar). 3: Hierro "
              "oxidado adornado con agujas afiladas como lanzas (DC 10 para trepar). 4: Cristal azul rematado por "
              "un espejo de plata colgado entre agujas en forma de cuerno (DC 15 para trepar).")


def _original(ruta: Path) -> Path:
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=500)
    y = 60
    for i, texto in enumerate(ELEMENTOS_EN, 1):
        p.insert_text((40, y), f"{i}:  {texto[:55]}", fontsize=8)
        y += 22
    doc.save(ruta)
    return ruta


def _traducido(ruta: Path, texto: str = FUNDIDO_ES, debajo: bool = False) -> Path:
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=500)
    carpeta, css = layout._fuentes_noto("Serif")
    layout.dibujar_texto(p, layout.html_parrafo(texto, 8, 0, css), [pymupdf.Rect(40, 50, 360, 140)], carpeta)
    if debajo:  # otro párrafo pegado debajo: no queda hueco para crecer
        layout.dibujar_texto(p, layout.html_parrafo("Texto que sigue. " * 40, 8, 0, css), [pymupdf.Rect(40, 68, 360, 480)], carpeta)
    doc.save(ruta)
    return ruta


def test_elementos_de_una_lista_fundida():
    numeros = {1, 2, 3, 4}
    items = lists.elementos(FUNDIDO_ES, numeros)
    assert items and len(items) == 4 and [x[:2] for x in items] == ["1:", "2:", "3:", "4:"]
    assert items[1].startswith("2: Mármol liso") and items[3].endswith("(DC 15 para trepar).")
    # Cursivas que cruzan de un elemento a otro: cada uno queda bien cerrado.
    con_cursiva = lists.elementos("1: <i>uno 2: dos</i> 3: tres", {1, 2, 3})
    assert con_cursiva == ["1: <i>uno</i>", "<i>2: dos</i>", "3: tres"]


@pytest.mark.parametrize(("texto", "numeros"), [
    (FUNDIDO_ES, {1, 2}),  # en el original no empezaban línea: era prosa
    ("Tira 1d6: 1: a. 2: b. 3: c.", {1, 2, 3}),  # no empieza por el número
    ("1: uno. 2: dos.", {1, 2}),  # dos elementos no son una lista que merezca recomponer
    ("1: uno. 3: tres. 5: cinco.", {1, 3, 5}),  # no son seguidos
    ("La sala mide (DC 10) y 10 pies.", set(range(1, 12))),
])
def test_no_es_lista_fundida(texto, numeros):
    assert lists.elementos(texto, numeros) is None


def test_separar_en_el_pdf(tmp_path):
    original, mono = _original(tmp_path / "o.pdf"), _traducido(tmp_path / "m.pdf")
    assert lists.numeros_de_linea(pymupdf.open(original)[0]) == {1, 2, 3, 4}
    assert lists.separar(mono, original, [1]) == 1
    lineas = [layout._texto(ln).strip() for b in layout._lineas(pymupdf.open(mono)[0]) for ln in b]
    inicios = [ln[:2] for ln in lineas if ln[:2] in {"1:", "2:", "3:", "4:"}]
    assert inicios == ["1:", "2:", "3:", "4:"]
    texto = " ".join(lineas)
    assert "Cristal ahumado" in texto and "en forma de cuerno" in texto
    assert lists.separar(mono, original, [1]) == 0  # ya separada: no se toca otra vez


def test_sin_hueco_se_queda_como_estaba(tmp_path):
    # Seis elementos cortos caben en una línea fundidos, pero no en seis líneas con el párrafo siguiente pegado.
    original = tmp_path / "o.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=500)
    for i in range(1, 7):
        p.insert_text((40, 40 + 14 * i), f"{i}: item", fontsize=8)
    doc.save(original)
    mono = _traducido(tmp_path / "m.pdf", texto="1: Uno. 2: Dos. 3: Tres. 4: Cuatro. 5: Cinco. 6: Seis.", debajo=True)
    antes = pymupdf.open(mono)[0].get_text()
    assert lists.separar(mono, original, [1]) == 0
    assert pymupdf.open(mono)[0].get_text() == antes


def test_numeros_pegados_y_en_negrita():
    """Así lo deja BabelDOC cuando el número va en otra letra: pegado al punto anterior y en negrita."""
    html_texto = ("<b>1:</b> Cristal ahumado (DC 10).<b>2:</b> Mármol liso (DC 15).<b>3:</b> Hierro (DC 10).")
    assert lists.elementos(html_texto, {1, 2, 3}) == ["<b>1:</b> Cristal ahumado (DC 10).", "<b>2:</b> Mármol liso (DC 15).",
                                                         "<b>3:</b> Hierro (DC 10)."]
