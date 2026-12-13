"""Fuentes del original y negritas de arranque en el texto traducido (engine/fonts.py)."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pylore.engine import fonts, layout


@pytest.mark.parametrize(("nombre", "clave"), [
    ("WIVTMU+BookAntiqua-Bold", "bookantiqua"), ("BookAntiqua", "bookantiqua"), ("BookAntiqua-Italic", "bookantiqua"),
    ("Palatino Linotype Bold", "palatinolinotype"), ("MinionPro-It", "minion"), ("ABCDEF+Times-Roman", "times"),
    ("Liberation Serif Bold Italic", "liberationserif"), ("P052-Roman", "p052"), ("Arial,BoldItalic", "arial"),
    ("Nimbus Roman Regular", "nimbusroman"), ("NimbusRoman-Bold", "nimbusroman"), ("Times New Roman", "timesnewroman"),
    ("TimesNewRomanPSMT", "timesnewroman"), ("ArialMT", "arial"), ("CooperBlaP", "cooperblap"), ("P052 Roman", "p052"),
])
def test_normalizar(nombre, clave):
    assert fonts.normalizar(nombre) == clave


def test_estilo_de():
    assert fonts.estilo_de("BookAntiqua", False, False) == "regular"
    assert fonts.estilo_de("BookAntiqua-Bold", False, False) == "bold"
    assert fonts.estilo_de("Minion-Italic", False, False) == "italic"
    assert fonts.estilo_de("X", True, True) == "bolditalic"
    assert fonts.estilo_de("CooperBlack", False, False) == "bold"


def test_es_negrita_por_marca_nombre_o_grosor():
    """La Cooper Black de Crypt of the Devil Lich no está marcada como negrita (peso 400), pero su trazo
    (StemV 212) es más del doble del de la letra del cuerpo (84)."""
    grosor = {"CooperBlaP": 212.0, "BookAntiqua": 84.0, "BookAntiqua-Bold": 124.0}
    span = lambda fuente, flags=0: {"font": fuente, "flags": flags}  # noqa: E731
    assert fonts.es_negrita(span("WIVTMU+CooperBlaP"), grosor, 84.0)
    assert fonts.es_negrita(span("BookAntiqua-Bold"), grosor, 84.0)
    assert fonts.es_negrita(span("Cualquiera", flags=16), {}, 0.0)
    assert fonts.es_negrita(span("Futura-Heavy"), {}, 0.0)
    assert not fonts.es_negrita(span("BookAntiqua"), grosor, 84.0)
    assert not fonts.es_negrita(span("BookAntiqua"), {}, 0.0)


@pytest.mark.parametrize(("html_texto", "entrada", "esperado"), [
    ("Lobo monstruoso: Ini +6; Atq mordisco", "Monster wolf:", "<b>Lobo monstruoso:</b> Ini +6; Atq mordisco"),
    ("Área 1-1d – Braseros de la Guía Nigromántica: Cuando los", "Area 1-1d – Braziers of Necromantic Guile:",
     "<b>Área 1-1d – Braseros de la Guía Nigromántica:</b> Cuando los"),
    ("<b>Niebla:</b> Ini +6", "Mist:", "<b>Niebla:</b> Ini +6"),  # ya en negrita: no se toca
    ("Texto sin arranque: nada", "", "Texto sin arranque: nada"),  # el original no tenía arranque
    ("Un párrafo muy largo sin dos puntos cerca del principio de la frase, y luego sí: aquí", "Mist:",
     "Un párrafo muy largo sin dos puntos cerca del principio de la frase, y luego sí: aquí"),
    ("<i>No muerto</i>: al caer", "Undying:", "<i>No muerto</i>: al caer"),  # con etiquetas antes: no se arriesga
])
def test_poner_entrada_en_negrita(html_texto, entrada, esperado):
    assert fonts.poner_entrada_en_negrita(html_texto, entrada) == esperado


def _familia(tmp_path: Path, nombre: str) -> fonts.Familia:
    """Familia con las fuentes que trae PyMuPDF (las mismas en Windows y Linux)."""
    archivos = {}
    for estilo, interna in (("regular", "tiro"), ("bold", "tibo"), ("italic", "tiit"), ("bolditalic", "tibi")):
        ruta = tmp_path / f"{nombre}-{estilo}.cff"
        ruta.write_bytes(pymupdf.Font(interna).buffer)
        archivos[estilo] = ruta
    return fonts.Familia(nombre, archivos)


def test_candidatas_y_eleccion(tmp_path):
    del_pdf = {"bookantiqua": fonts.Familia("BookAntiqua", {"regular": tmp_path / "no-existe.ttf"})}
    p052 = _familia(tmp_path, "P052")
    sistema = {"p052": p052}
    # Primero la del propio PDF, luego las parecidas del sistema.
    assert [f.nombre for f in fonts.candidatas("WIVTMU+BookAntiqua", del_pdf, sistema)] == ["BookAntiqua", "P052"]
    # La del PDF no sirve (archivo ilegible): se elige la parecida, que tiene todas las letras.
    assert fonts.elegir("BookAntiqua", "Lobo monstruoso: ñandú", {"bold"}, del_pdf, sistema) is p052
    assert fonts.elegir("FuenteRarísima", "hola", set(), del_pdf, sistema) is None
    # Una variante de una familia conocida usa las parecidas de esa familia.
    garamond = _familia(tmp_path, "EBGaramond")
    assert fonts.candidatas("GaramondPremierPro-Regular", {}, {"ebgaramond": garamond}) == [garamond]
    assert not p052.tiene("漢字", set())  # letras que no tiene: no se usa


def test_indice_del_sistema(tmp_path):
    carpeta = tmp_path / "fuentes"
    carpeta.mkdir()
    for nombre, interna in (("NimbusRoman-Regular.otf", "tiro"), ("NimbusRoman-Bold.otf", "tibo")):
        (carpeta / nombre).write_bytes(pymupdf.Font(interna).buffer)
    (carpeta / "roto.ttf").write_bytes(b"no es una fuente")
    indice = fonts.indice_sistema((carpeta,))
    assert set(indice["nimbusroman"].archivos) == {"regular", "bold"}


def test_css_copia_los_archivos(tmp_path):
    familia = _familia(tmp_path, "P052")
    reglas = fonts.css(familia, tmp_path / "trabajo")
    assert reglas.count("@font-face") == 4 and "font-weight: bold" in reglas and "font-style: italic" in reglas
    assert len(list((tmp_path / "trabajo").iterdir())) == 4


def test_reescribe_con_la_fuente_y_recupera_la_negrita(tmp_path, monkeypatch):
    """Un párrafo «de BabelDOC» (en otra letra) cuyo original iba en una fuente con un arranque en
    negrita: se reescribe con la fuente elegida y con el arranque en negrita."""
    original_ruta, mono_ruta = tmp_path / "o.pdf", tmp_path / "m.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=300)
    p.insert_text((40, 60), "Monster wolf:", fontname="tibo", fontsize=10)
    p.insert_text((40 + pymupdf.get_text_length("Monster wolf: ", "tibo", 10), 60), "Init +6; Atk bite +8 melee.", fontname="tiro", fontsize=10)
    doc.save(original_ruta)
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=300)
    p.insert_text((40, 60), "Lobo monstruoso: Ini +6; Atq mordisco +8 cuerpo a cuerpo.", fontname="helv", fontsize=10)
    doc.save(mono_ruta)
    familia = _familia(tmp_path, "Times")
    monkeypatch.setattr(layout, "_es_babeldoc", lambda fuente: fuente.startswith(("Helvetica", "Noto")))
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": familia})
    assert fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f") == 1
    spans = [s for b in pymupdf.open(mono_ruta)[0].get_text("dict")["blocks"] for ln in b["lines"] for s in ln["spans"]]
    texto = "".join(s["text"] for s in spans)
    assert "Lobo monstruoso:" in texto and "Helvetica" not in {s["font"] for s in spans}
    negrita = next(s for s in spans if "Lobo" in s["text"])
    assert negrita["flags"] & 16 or "Bold" in negrita["font"]
    # Ya reescrito: otra pasada no lo toca.
    assert fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f") == 0
