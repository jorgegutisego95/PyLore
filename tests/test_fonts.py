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


@pytest.mark.parametrize(("nombre", "clave"), [
    ("MyriadPro-Regular", "myriad"), ("Myriad Pro Condensed", "myriadcondensed"), ("MyriadPro-CondIt", "myriadcondensed"),
    ("MyriadPro-SemiboldCond", "myriadcondensed"), ("Arial Narrow", "arialcondensed"), ("Open Sans Light", "opensanslight"),
    ("MarcellusSC-Regular", "marcellussc"),
])
def test_una_variante_estrecha_o_fina_es_otra_familia(nombre, clave):
    """La Myriad Pro Condensed del tester salía en lugar de la Myriad Pro normal: eran la misma «familia»."""
    assert fonts.normalizar(nombre) == clave


def test_nombre_visible_sin_estilo():
    assert fonts.nombre_familia("C059 Bold Italic") == "C059"
    assert fonts.nombre_familia("MyriadPro-Regular") == "Myriad Pro"
    assert fonts.nombre_familia("MyriadPro-SemiboldCond") == "Myriad Pro"
    assert fonts.nombre_familia("JI-Pipals") == "JI Pipals"
    assert fonts.nombre_familia("MarcellusSC-Regular") == "Marcellus SC"
    assert fonts.nombre_familia("Myriad Pro Condensed") == "Myriad Pro Condensed"


def test_letras_sin_dibujo_no_cuentan(tmp_path, monkeypatch):
    """Las fuentes recortadas del PDF dicen tener la «á» pero no la dibujan: solo se comprueba
    dibujándola, y solo en las del PDF (las instaladas están completas)."""
    familia = _familia(tmp_path, "Recortada")
    assert fonts._dibuja(str(familia.archivos["regular"]), "a")
    assert familia.tiene("canción", set())
    monkeypatch.setattr(fonts, "_dibuja", lambda ruta, c: c != "ó")
    familia.recortada = True
    assert not familia.tiene("canción", set())
    assert familia.tiene("cancion", set())


def test_letras_necesarias_por_idioma():
    es = fonts.letras_necesarias("es", "Hello ©ł")
    assert {"ñ", "á", "¿", "¡", "H", "e"} <= set(es) and "©" not in es and "ł" not in es
    assert "ß" in fonts.letras_necesarias("de")
    assert fonts.letras_necesarias("zh-CN", "Hello") == ""  # otra escritura: se queda la letra de BabelDOC


def _plan(tmp_path, monkeypatch, sistema, **kw):
    original = tmp_path / "o.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(original)
    monkeypatch.setattr(fonts, "familias_del_original", lambda d, p: {
        "marcellus": {"nombre": "Marcellus-Regular", "letras": 100, "texto": set("Rules"), "xrefs": [1]}})
    monkeypatch.setattr(fonts, "_referencia", lambda d, x: pymupdf.Font("tiro"))
    monkeypatch.setattr(fonts, "extraer_del_pdf", lambda *a: {})
    fonts._PARECIDAS.clear()
    return fonts.planificar(original, [1], kw.pop("lang", "es"), tmp_path / "f", sistema=sistema, **kw)["marcellus"]


def _sola(tmp_path, nombre, interna) -> fonts.Familia:
    ruta = tmp_path / f"{nombre}.cff"
    ruta.write_bytes(pymupdf.Font(interna).buffer)
    return fonts.Familia(nombre, {"regular": ruta})


def test_plan_usa_la_instalada_y_si_no_la_mas_parecida(tmp_path, monkeypatch):
    times, helv, mono = _sola(tmp_path, "Times", "tiro"), _sola(tmp_path, "Helvetica", "helv"), _sola(tmp_path, "Courier", "cour")
    marcellus = _sola(tmp_path, "Marcellus", "helv")
    # Instalada: se usa, sin preguntar ni buscar parecidas.
    e = _plan(tmp_path, monkeypatch, {"marcellus": marcellus, "times": times})
    assert (e.origen, e.familia, e.opciones) == ("instalada", marcellus, [])
    # No instalada: la más parecida (la referencia es una Times), nunca una de ancho fijo.
    e = _plan(tmp_path, monkeypatch, {"helvetica": helv, "times": times, "courier": mono}, con_opciones=True)
    assert e.origen == "parecida" and e.familia is times
    assert [o[1] for o in e.opciones] == ["Times", "Helvetica"]
    # La que eligió el usuario manda; un archivo propio también.
    e = _plan(tmp_path, monkeypatch, {"helvetica": helv, "times": times}, elegidas={"marcellus": "sistema:helvetica"})
    assert (e.origen, e.familia) == ("elegida", helv)
    propias = tmp_path / "propias"
    propias.mkdir()
    (propias / "Mia.otf").write_bytes(pymupdf.Font("tibo").buffer)
    e = _plan(tmp_path, monkeypatch, {"times": times}, elegidas={"marcellus": "archivo:Mia.otf"}, carpeta_elegidas=propias)
    assert e.origen == "elegida" and e.familia.archivos["regular"] == propias / "Mia.otf"
    # Otra escritura: ninguna (se queda la letra de BabelDOC).
    assert _plan(tmp_path, monkeypatch, {"times": times}, lang="ja").familia is None


def test_de_plan_no_mezcla_fuentes(tmp_path):
    times = _sola(tmp_path, "Times", "tiro")
    plan = {"marcellus": times, "myriad": None}
    assert fonts.de_plan(plan, "YKGIJH+Marcellus-Regular", "Reglas", set(), {}, {}) is times
    assert fonts.de_plan(plan, "Marcellus-Regular", "漢字", set(), {}, {}) is None  # le falta una letra: entero en Noto
    assert fonts.de_plan(plan, "MyriadPro-Regular", "Reglas", set(), {}, {"myriad": times}) is None
    assert fonts.plan_desde_json(fonts.plan_a_json(plan))["marcellus"].archivos == times.archivos


def test_vuelve_al_tamano_del_original_creciendo_hacia_abajo(tmp_path, monkeypatch):
    """Lo que pedía el tester: BabelDOC dejó el párrafo traducido al 70 % para que cupiera en el hueco
    del original, pero debajo hay sitio. Se reescribe al tamaño del original, ocupando ese hueco."""
    original_ruta, mono_ruta = tmp_path / "o.pdf", tmp_path / "m.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.insert_textbox(pymupdf.Rect(40, 50, 360, 90), "The tier specifies the maximum number of Action cards you can play "
                     "in a Combat turn.", fontname="tiro", fontsize=10)
    doc.save(original_ruta)
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.insert_textbox(pymupdf.Rect(40, 50, 360, 90), "El nivel indica el número máximo de cartas de Acción que puedes jugar "
                     "en un turno de Combate, contando también las cartas mejoradas.", fontname="helv", fontsize=7)
    doc.save(mono_ruta)
    familia = _familia(tmp_path, "Times")
    monkeypatch.setattr(layout, "_es_babeldoc", lambda fuente: fuente.startswith(("Helvetica", "Noto")))
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": familia})
    assert fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f") == 1
    spans = [s for b in pymupdf.open(mono_ruta)[0].get_text("dict")["blocks"] for ln in b["lines"] for s in ln["spans"]]
    assert min(s["size"] for s in spans if s["text"].strip()) >= 9.9
    assert "Combate" in "".join(s["text"] for s in spans)


def test_al_crecer_no_pisa_el_parrafo_siguiente(tmp_path, monkeypatch):
    """Dos párrafos seguidos que BabelDOC encogió: el primero vuelve a su tamaño, pero no puede crecer
    encima del segundo (que también se reescribe)."""
    original_ruta, mono_ruta = tmp_path / "o.pdf", tmp_path / "m.pdf"
    ingles = "The tier specifies the maximum number of Action cards you can play in a Combat turn."
    espanol = ("El nivel indica el número máximo de cartas de Acción que puedes jugar en un turno de Combate, "
               "contando también las cartas mejoradas por el jugador. ") * 2
    cajas = (pymupdf.Rect(40, 50, 360, 92), pymupdf.Rect(40, 96, 360, 138))
    for ruta, texto, fuente, tamano in ((original_ruta, ingles, "tiro", 10), (mono_ruta, espanol, "helv", 7)):
        doc = pymupdf.open()
        p = doc.new_page(width=400, height=400)
        for caja in cajas:
            assert p.insert_textbox(caja, texto, fontname=fuente, fontsize=tamano) >= 0
        doc.save(ruta)
    familia = _familia(tmp_path, "Times")
    monkeypatch.setattr(layout, "_es_babeldoc", lambda fuente: fuente.startswith(("Helvetica", "Noto")))
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": familia})
    fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f")
    lineas = [ln for b in pymupdf.open(mono_ruta)[0].get_text("dict")["blocks"] for ln in b["lines"] if "".join(s["text"] for s in ln["spans"]).strip()]
    primero = [ln for ln in lineas if ln["bbox"][1] < 94]
    segundo = [ln for ln in lineas if ln["bbox"][1] >= 94]
    assert primero and segundo
    assert max(ln["bbox"][3] for ln in primero) <= min(ln["bbox"][1] for ln in segundo) + 1
