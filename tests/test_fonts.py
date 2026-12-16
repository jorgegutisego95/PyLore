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


def test_indice_con_estilo_solo_en_el_nombre_del_archivo(tmp_path):
    """Archivos que dicen todos «Regular» por dentro («Fam-B.ttf», «-L», «-M», «-R»): se tomaba el primero
    por orden (la negrita) como normal y no había negrita. El estilo sale del nombre del archivo."""
    carpeta = tmp_path / "fuentes"
    carpeta.mkdir()
    regular = pymupdf.Font("tiro").buffer
    for nombre in ("Fam-B.ttf", "Fam-BI.ttf", "Fam-C.ttf", "Fam-L.ttf", "Fam-R.ttf", "Fam-RI.ttf"):
        (carpeta / nombre).write_bytes(regular)  # el mismo nombre interno en todas
    archivos = fonts.indice_sistema((carpeta,))["fam"].archivos
    assert {e: r.name for e, r in archivos.items()} == {
        "regular": "Fam-R.ttf", "bold": "Fam-B.ttf", "italic": "Fam-RI.ttf", "bolditalic": "Fam-BI.ttf"}


def test_una_fuente_variable_no_cuenta_como_negrita(tmp_path, monkeypatch):
    """Ubuntu reciente: «Ubuntu-B.ttf» y «Ubuntu-R.ttf» enlazan con la misma fuente variable y MuPDF la dibuja
    siempre en normal. Esa familia queda sin negrita (el plan busca otra que sí la tenga)."""
    carpeta = tmp_path / "fuentes"
    carpeta.mkdir()
    for nombre in ("Fam-B.ttf", "Fam-R.ttf", "Fam-RI.ttf"):
        (carpeta / nombre).write_bytes(pymupdf.Font("tiro").buffer)
    monkeypatch.setattr(fonts, "es_variable", lambda ruta: ruta.name in ("Fam-B.ttf", "Fam-R.ttf"))
    archivos = fonts.indice_sistema((carpeta,))["fam"].archivos
    assert "bold" not in archivos and archivos["regular"].name in ("Fam-B.ttf", "Fam-R.ttf")


def test_es_variable_lee_la_tabla_fvar(tmp_path):
    estatica = tmp_path / "e.ttf"
    estatica.write_bytes(pymupdf.Font("tiro").buffer)
    variable = tmp_path / "v.ttf"
    registros = b"".join(etiqueta + bytes(12) for etiqueta in (b"cmap", b"fvar", b"glyf"))
    variable.write_bytes(b"\x00\x01\x00\x00" + (3).to_bytes(2, "big") + bytes(6) + registros)
    assert not fonts.es_variable(estatica) and fonts.es_variable(variable)
    assert not fonts.es_variable(tmp_path / "no-existe.ttf")


def test_un_plan_guardado_con_la_negrita_como_normal_se_corrige(tmp_path):
    carpeta = tmp_path / "fuentes"
    carpeta.mkdir()
    for nombre in ("Fam-B.ttf", "Fam-R.ttf"):
        (carpeta / nombre).write_bytes(pymupdf.Font("tiro").buffer)
    sistema = fonts.indice_sistema((carpeta,))
    viejo = {"myriadpro": {"nombre": sistema["fam"].nombre, "recortada": False, "archivos": {"regular": str(carpeta / "Fam-B.ttf")}},
             "otra": {"nombre": sistema["fam"].nombre, "recortada": False, "archivos": {"regular": str(tmp_path / "mia.ttf")}}}
    plan = fonts.plan_desde_json(viejo, sistema)
    assert plan["myriadpro"].archivos["regular"].name == "Fam-R.ttf" and plan["myriadpro"].archivos["bold"].name == "Fam-B.ttf"
    assert plan["otra"].archivos == {"regular": tmp_path / "mia.ttf"}  # archivo elegido por el usuario: no se toca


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


def test_una_fuente_del_equipo_que_no_se_puede_dibujar_no_tumba_el_plan(tmp_path, monkeypatch):
    """En Windows hay fuentes que MuPDF abre pero no sabe escribir en un PDF («substitute font creation
    is not implemented yet»): esa se descarta y las demás se siguen comparando (antes no había plan,
    no salía la ventana de elegir fuente y el texto acababa con otra letra)."""
    times, rota = _sola(tmp_path, "Times", "tiro"), _sola(tmp_path, "Rota", "helv")
    mascara = fonts._mascara

    def falla_con_la_rota(fuente, letras, tamano=32.0):
        if fuente.name.startswith("Nimbus Sans"):
            raise RuntimeError("code=6: substitute font creation is not implemented yet")
        return mascara(fuente, letras, tamano)

    monkeypatch.setattr(fonts, "_mascara", falla_con_la_rota)
    e = _plan(tmp_path, monkeypatch, {"rota": rota, "times": times}, con_opciones=True)
    assert e.origen == "parecida" and e.familia is times
    assert [o[1] for o in e.opciones] == ["Times"]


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


def test_al_crecer_no_pisa_lo_que_se_compone_despues(tmp_path, monkeypatch):
    """Pág. 4 de Ruins: debajo del párrafo está el hueco de un párrafo con icono (o de una tabla), que se
    escribe después. Al reescribir el de arriba ese hueco parecía libre, crecía encima y se pisaban."""
    original_ruta, mono_ruta = tmp_path / "o.pdf", tmp_path / "m.pdf"
    ingles = "The tier specifies the maximum number of Action cards you can play in a Combat turn."
    espanol = ("El nivel indica el número máximo de cartas de Acción que puedes jugar en un turno de Combate, "
               "contando también las cartas mejoradas por el jugador. ") * 2
    caja = pymupdf.Rect(40, 50, 360, 92)
    for ruta, texto, fuente, tamano in ((original_ruta, ingles, "tiro", 10), (mono_ruta, espanol, "helv", 7)):
        doc = pymupdf.open()
        assert doc.new_page(width=400, height=400).insert_textbox(caja, texto, fontname=fuente, fontsize=tamano) >= 0
        doc.save(ruta)
    familia = _familia(tmp_path, "Times")
    monkeypatch.setattr(layout, "_es_babeldoc", lambda fuente: fuente.startswith(("Helvetica", "Noto")))
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": familia})
    reservada = pymupdf.Rect(40, 96, 360, 138)
    fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f", reservadas={1: [tuple(reservada)]})
    lineas = [ln for b in pymupdf.open(mono_ruta)[0].get_text("dict")["blocks"] for ln in b["lines"]
              if "".join(s["text"] for s in ln["spans"]).strip()]
    assert lineas and max(ln["bbox"][3] for ln in lineas) <= reservada.y0 + 1


def _etiqueta(tmp_path, monkeypatch, espanol: str):
    """Etiqueta estrecha y centrada bajo una ilustración («39 Event / cards»), traducida y encogida por
    BabelDOC (a la izquierda). Devuelve los fragmentos de la página tras aplicar las fuentes."""
    original_ruta, mono_ruta = tmp_path / "o.pdf", tmp_path / "m.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=300)
    for texto, y in (("39 Event", 60), ("cards", 72)):
        ancho = pymupdf.get_text_length(texto, "tiro", 10)
        p.insert_text((100 - ancho / 2, y), texto, fontname="tiro", fontsize=10)
    doc.save(original_ruta)
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=300)
    assert p.insert_textbox(pymupdf.Rect(78, 51, 122, 76), espanol, fontname="helv", fontsize=5) >= 0
    doc.save(mono_ruta)
    familia = _familia(tmp_path, "Times")
    monkeypatch.setattr(layout, "_es_babeldoc", lambda fuente: fuente.startswith(("Helvetica", "Noto")))
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": familia})
    fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f")
    with pymupdf.open(mono_ruta) as d:
        return [s for b in d[0].get_text("dict")["blocks"] for ln in b["lines"] for s in ln["spans"] if s["text"].strip()]


def test_una_palabra_que_no_cabe_de_ancho_no_se_corta(tmp_path, monkeypatch):
    """Lo que vio el tester («arta», «14 r a s treador»): al volver al tamaño del original, una palabra
    más ancha que la etiqueta se salía por la derecha, cortada. O cabe entera o se queda como estaba."""
    spans = _etiqueta(tmp_path, monkeypatch, "39 cartas de Superespecialización")
    texto = " ".join(s["text"] for s in spans)
    assert "Superespecialización" in texto.replace(" ", "")
    assert max(s["bbox"][2] for s in spans) <= 122.5


def test_una_etiqueta_centrada_sigue_centrada(tmp_path, monkeypatch):
    spans = _etiqueta(tmp_path, monkeypatch, "39 cartas de evento y de encuentro")  # dos líneas en BabelDOC
    assert max(s["size"] for s in spans) > 7  # se ha reescrito a un tamaño cercano al original
    lineas = {}
    for s in spans:
        lineas.setdefault(round(s["bbox"][1]), []).append(s["bbox"])
    centros = [(min(b[0] for b in bs) + max(b[2] for b in bs)) / 2 for bs in lineas.values()]
    assert len(centros) >= 2 and all(abs(c - 100) < 2 for c in centros)


def test_el_texto_oculto_en_el_original_no_se_saca_encima(tmp_path, monkeypatch):
    """«PLAYER 2 HAND AREA» del tester: en el original el texto queda debajo de una imagen. Reescrito en
    una capa encima se vería; no se toca. El párrafo visible de al lado sí se reescribe."""
    original_ruta, mono_ruta = tmp_path / "o.pdf", tmp_path / "m.pdf"
    tapa = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    tapa.set_rect(tapa.irect, (40, 40, 160))
    for ruta, texto, fuente, tamano in ((original_ruta, "PLAYER 2 HAND AREA", "tiro", 10),
                                        (mono_ruta, "ZONA DE MANO DEL JUGADOR 2", "helv", 6)):
        doc = pymupdf.open()
        p = doc.new_page(width=300, height=300)
        p.insert_text((40, 60), "Visible rules text." if fuente == "tiro" else "Texto visible de reglas.", fontname=fuente, fontsize=tamano)
        p.insert_text((40, 160), texto, fontname=fuente, fontsize=tamano)
        p.insert_image(pymupdf.Rect(30, 140, 260, 175), pixmap=tapa)  # la imagen va encima del texto
        doc.save(ruta)
    familia = _familia(tmp_path, "Times")
    monkeypatch.setattr(layout, "_es_babeldoc", lambda fuente: fuente.startswith(("Helvetica", "Noto")))
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": familia})
    assert fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f") == 1  # solo el visible
    with pymupdf.open(mono_ruta) as d:
        oculto = [s for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"] if "MANO" in s["text"]]
    assert oculto and all(s["font"].startswith("Helvetica") for s in oculto)


def test_un_titulo_de_una_linea_no_se_parte_en_dos(tmp_path, monkeypatch):
    """Títulos en cintas («Component List» → «Lista de componentes»): BabelDOC lo encoge para que quepa en
    una línea; al volver al tamaño del original se partía en dos y se salía de la cinta por debajo."""
    original_ruta, mono_ruta = tmp_path / "o.pdf", tmp_path / "m.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=300)
    p.insert_text((40, 60), "Component List", fontname="tiro", fontsize=14)
    doc.save(original_ruta)
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=300)
    ancho = pymupdf.get_text_length("Component List", "tiro", 14)
    tamano = 14 * ancho / pymupdf.get_text_length("Lista de componentes", "helv", 14)
    p.insert_text((40, 60), "Lista de componentes", fontname="helv", fontsize=tamano)
    doc.save(mono_ruta)
    familia = _familia(tmp_path, "Times")
    monkeypatch.setattr(layout, "_es_babeldoc", lambda fuente: fuente.startswith(("Helvetica", "Noto")))
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": familia})
    fonts.respetar(mono_ruta, original_ruta, [1], tmp_path / "f")
    with pymupdf.open(mono_ruta) as d:
        lineas = [ln for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", []) if "".join(s["text"] for s in ln["spans"]).strip()]
    assert len(lineas) == 1 and "componentes" in "".join(s["text"] for s in lineas[0]["spans"])


def test_la_sustituta_por_defecto_tiene_los_estilos_del_original(tmp_path, monkeypatch):
    """Si el original usa negrita, la sustituta elegida por defecto es la más parecida que tenga negrita
    (una sin ella dejaba los títulos finos)."""
    original = tmp_path / "o.pdf"
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 60), "Discard Area", fontname="hebo", fontsize=9)
    p.insert_text((50, 80), "Here the players will place all resolved event cards.", fontname="helv", fontsize=9)
    doc.save(original)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    sin_negrita = _familia(tmp_path / "a", "Alfa")
    sin_negrita.archivos.pop("bold", None)
    con_negrita = _familia(tmp_path / "b", "Beta")
    assert "bold" in con_negrita.archivos
    sistema = {"alfa": sin_negrita, "beta": con_negrita}
    monkeypatch.setattr(fonts, "parecidas", lambda *a, **k: [("alfa", "Alfa", 0.9), ("beta", "Beta", 0.8)])
    plan = fonts.planificar(original, [1], "es", tmp_path / "f", sistema=sistema)
    assert plan["helvetica"].familia is con_negrita
