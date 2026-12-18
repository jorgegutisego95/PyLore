"""Páginas escaneadas: OCR propio, párrafos, traducción y página rehecha con su fondo (engine/scanned.py)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from pylore.engine import scanned
from pylore.engine.scanned import Linea, PaginaEscaneada, Parrafo

PROSA = [
    "The primary worshippers of Mordiggian are men and",
    "women who, through vile rituals and necrophagy, have",
    "transformed themselves into hideous flesh-eating mon-",
    "strosities. As such, these death cultists are not truly",
    "undead but rather a perverse parody of un-death.",
    "Yet their soulless nature and sluggish decline into",
    "un-death allows them to be turned by clerics.",
]


def _lineas(textos, x0=40.0, y0=100.0, alto=11.0, paso=13.0, ancho=260.0):
    return [Linea((x0, y0 + i * paso, x0 + ancho, y0 + i * paso + alto), t) for i, t in enumerate(textos)]


def test_pagina_de_texto_frente_a_mapa_o_portada():
    assert scanned.es_pagina_de_texto(_lineas(PROSA))
    assert not scanned.es_pagina_de_texto(_lineas(["CRYPT OF THE", "DEVIL LICH", "GOODMAN", "GAMES", "DCC RPG",
                                                   "A VICIOUS DCC RPG DUNGEON CRAWL"]))  # portada
    assert not scanned.es_pagina_de_texto(_lineas(["7 (or 7a)", "N", "Level 1", "HALLS OF SORROW", "-5 Feet", "S", "9"]))  # mapa
    assert not scanned.es_pagina_de_texto(_lineas(PROSA[:3]))  # muy poco texto


def test_parrafos_columnas_huecos_y_guiones():
    izquierda = _lineas(PROSA)
    derecha = _lineas(["Area 1-2 - Halls of Opulence: You tread a massive hall", "built of pure white marble."], x0=320)
    titulo = [Linea((360.0, 60.0, 520.0, 76.0), "DEATH CULT OF THE CORPSE GOD")]
    segundo = _lineas(["A second paragraph after a gap starts here", "and goes on."], y0=220)
    pars = scanned.parrafos(izquierda + segundo + derecha + titulo)
    textos = [p.texto for p in pars]
    assert textos[0].startswith("The primary worshippers") and "monstrosities." in textos[0]  # guion de partir unido
    assert "un-death allows" in textos[0]  # el guion de verdad se queda
    assert textos[1].startswith("A second paragraph")  # el hueco separa párrafos
    assert any(t.startswith("Area 1-2") for t in textos) and "DEATH CULT OF THE CORPSE GOD" in textos
    assert next(p for p in pars if p.texto.startswith("DEATH")).centrado
    assert not pars[0].centrado


def test_fin_de_parrafo_sin_hueco():
    """Una línea corta que acaba en punto cierra el párrafo aunque no haya hueco debajo."""
    lineas = _lineas(["First paragraph runs across the whole width of column", "and ends here."], ancho=260)
    lineas[1] = Linea((40.0, lineas[1].caja[1], 140.0, lineas[1].caja[3]), "and ends here.")
    lineas += _lineas(["Second paragraph starts right below with no gap at all"], y0=126)
    assert [p.texto[:6] for p in scanned.parrafos(lineas)] == ["First ", "Second"]


def test_prompt_lectura_y_guardado(tmp_path):
    paginas = [PaginaEscaneada(3, [Parrafo((1, 2, 3, 4), "Hello there.", 11.0, [(1, 2, 3, 4)])])]
    prompt = scanned.prompt_traduccion(paginas, "Spanish")
    assert json.loads(prompt.split("\n\n", 1)[1]) == [{"id": "3:0", "input": "Hello there."}]
    assert "OCR" in prompt
    respuesta = json.dumps([{"id": "3:0", "output": " Hola. "}, {"id": "9:9", "output": "x"}])
    assert scanned.leer_traducciones(respuesta, paginas) == {"3:0": "Hola."}
    assert scanned.leer_traducciones("roto", paginas) == {}
    scanned.guardar(paginas, tmp_path / "s.json")
    assert scanned.cargar(tmp_path / "s.json") == paginas
    assert scanned.cargar(tmp_path / "no.json") is None


def _escaneado(ruta: Path, fondo=(235, 225, 200)) -> Path:
    """PDF de una página que es solo una imagen: texto «impreso» sobre un fondo de color papel."""
    origen = pymupdf.open()
    p = origen.new_page(width=400, height=300)
    p.draw_rect(p.rect, color=None, fill=[c / 255 for c in fondo])
    for i, t in enumerate(PROSA):
        p.insert_text((40, 60 + i * 16), t, fontsize=11)
    pix = p.get_pixmap(dpi=144)
    doc = pymupdf.open()
    nueva = doc.new_page(width=400, height=300)
    nueva.insert_image(nueva.rect, pixmap=pix)
    doc.save(ruta)
    return ruta


class _OcrFalso:
    """Devuelve las líneas que sabemos que hay en `_escaneado` (en píxeles a ESCALA)."""

    def __call__(self, _png):
        e = scanned.ESCALA
        cajas = [[(40 * e, (50 + i * 16) * e), (300 * e, (50 + i * 16) * e), (300 * e, (63 + i * 16) * e), (40 * e, (63 + i * 16) * e)]
                 for i in range(len(PROSA))]
        return SimpleNamespace(boxes=cajas, txts=list(PROSA), scores=[0.95] * len(PROSA))


def test_de_principio_a_fin(tmp_path):
    original = _escaneado(tmp_path / "scan.pdf")
    assert scanned.candidatas(original, [1]) == [1]
    paginas = scanned.analizar(original, [1], _OcrFalso())
    assert len(paginas) == 1 and paginas[0].parrafos
    traducciones = {paginas[0].clave(i): "Los principales adoradores de Mordiggian son hombres y mujeres." for i in range(len(paginas[0].parrafos))}
    mono = tmp_path / "mono.pdf"
    mono.write_bytes(original.read_bytes())
    avisos: list[tuple[int, int]] = []
    assert scanned.sustituir(mono, original, {1: 0}, paginas, traducciones, lambda i, n: avisos.append((i, n))) == 1
    assert avisos == [(1, 1)]
    pagina = pymupdf.open(mono)[0]
    assert "Los principales adoradores" in pagina.get_text()
    # Sin recuadros blancos: donde estaba el texto ahora está el fondo de papel.
    # Últimas líneas del original: la traducción (más corta) ya no llega ahí.
    pix = pagina.get_pixmap(dpi=72, clip=pymupdf.Rect(45, 140, 290, 160))
    muestras = [pix.pixel(x, y) for x in range(0, pix.width, 5) for y in range(pix.height)]
    claros = [m for m in muestras if sum(m) > 600]
    blancos_puros = [m for m in muestras if min(m) > 250]
    assert len(claros) > len(muestras) * 0.6 and len(blancos_puros) < len(muestras) * 0.2


def test_sin_traducciones_no_se_toca(tmp_path):
    original = _escaneado(tmp_path / "scan.pdf")
    paginas = scanned.analizar(original, [1], _OcrFalso())
    mono = tmp_path / "mono.pdf"
    mono.write_bytes(original.read_bytes())
    assert scanned.sustituir(mono, original, {1: 0}, paginas, {}) == 0
    assert pymupdf.open(mono)[0].get_text().strip() == ""


def _dos_fondos(ruta: Path) -> Path:
    """Página escaneada con una columna oscura de letra blanca y otra clara de letra negra."""
    origen = pymupdf.open()
    p = origen.new_page(width=400, height=300)
    p.draw_rect(pymupdf.Rect(0, 0, 200, 300), color=None, fill=(0.05, 0.1, 0.2))
    p.insert_text((20, 60), "White words over a dark panel", fontsize=11, color=(1, 1, 1))
    p.insert_text((220, 60), "Black words over plain paper", fontsize=11, color=(0, 0, 0))
    pix = p.get_pixmap(dpi=144)
    doc = pymupdf.open()
    nueva = doc.new_page(width=400, height=300)
    nueva.insert_image(nueva.rect, pixmap=pix)
    doc.save(ruta)
    return ruta


def test_cada_parrafo_conserva_su_color(tmp_path):
    """Con un solo color por página, en Solar_175 salía gris oscuro sobre fondo oscuro y gris claro sobre blanco."""
    with pymupdf.open(_dos_fondos(tmp_path / "scan.pdf")) as doc:
        imagen = scanned._imagen(doc[0])
    claro = scanned._medir(imagen, Linea((20.0, 50.0, 175.0, 63.0), "White words over a dark panel"))
    oscuro = scanned._medir(imagen, Linea((220.0, 50.0, 370.0, 63.0), "Black words over plain paper"))
    assert min(claro.color) > 200 and max(oscuro.color) < 60


def test_un_color_ilegible_sobre_su_fondo_se_cambia_por_blanco_o_negro():
    import numpy as np

    oscuro = np.full((100, 100, 3), 30, dtype=np.uint8)
    caja = pymupdf.Rect(0, 0, 40, 40)
    assert scanned.color_legible((60, 60, 60), oscuro, caja) == (255, 255, 255)
    assert scanned.color_legible((240, 200, 40), oscuro, caja) == (240, 200, 40)


def test_cifras_sueltas_rotulos_y_renglones_partidos():
    """Los números de un icono no se borran; «Location: …» empieza párrafo; un título partido se une."""
    lineas = [Linea((40.0, 40.0, 56.0, 51.0), "16"),
              Linea((40.0, 100.0, 300.0, 111.0), "Megastructure: DRUM Defence Cannon"),
              Linea((40.0, 113.0, 300.0, 124.0), "Location: Mars"),
              Linea((40.0, 200.0, 100.0, 222.0), "CONT"), Linea((104.0, 200.0, 170.0, 222.0), "ENTS")]
    textos = [p.texto for p in scanned.parrafos(lineas)]
    assert "16" not in textos and "CONT ENTS" in textos
    assert "Megastructure: DRUM Defence Cannon" in textos and "Location: Mars" in textos


def test_el_hueco_de_un_parrafo_no_pisa_al_de_abajo():
    arriba = Parrafo((40, 40, 200, 52), "A", 12.0, [(40, 40, 200, 52)])
    abajo = Parrafo((40, 58, 200, 70), "B", 12.0, [(40, 58, 200, 70)])
    lado = Parrafo((230, 40, 300, 52), "C", 12.0, [(230, 40, 300, 52)])
    hueco = scanned.hueco_disponible(arriba, [arriba, abajo, lado], pymupdf.Rect(0, 0, 400, 300))
    assert hueco.y1 <= 58 and 200 < hueco.x1 <= 229


def test_la_pagina_rehecha_no_pesa_como_un_png(tmp_path):
    original = _escaneado(tmp_path / "scan.pdf")
    paginas = scanned.analizar(original, [1], _OcrFalso())
    traducciones = {paginas[0].clave(i): "Texto traducido." for i in range(len(paginas[0].parrafos))}
    mono = tmp_path / "mono.pdf"
    mono.write_bytes(original.read_bytes())
    scanned.sustituir(mono, original, {1: 0}, paginas, traducciones)
    with pymupdf.open(mono) as doc:
        assert {imagen[8] for imagen in doc[0].get_images(full=True)} == {"DCTDecode"}


def test_un_titulo_centrado_no_se_funde_con_su_texto():
    lineas = [Linea((150.0, 100.0, 290.0, 112.0), "Setting up the Trade Row"),
              Linea((40.0, 114.0, 420.0, 125.0), "This row of cards indicates the actions you can take when")]
    assert len(scanned.parrafos(lineas)) == 2


def test_una_entrada_mal_escrita_no_tira_las_demas():
    """Solar_175: entradas sin «"id":» hacían que se descartara la respuesta entera (407 párrafos)."""
    paginas = [PaginaEscaneada(14, [Parrafo((1, 2, 3, 4), t, 11.0, [(1, 2, 3, 4)]) for t in ("One", "Two", "Three")])]
    respuesta = '[\n  {"id": "14:0", "output": "Uno {a}"},\n  {"14:1", "output": "Dos"},\n  {"id": "14:2", "output": "Tres"}\n]'
    assert scanned.leer_traducciones(respuesta, paginas) == {"14:0": "Uno {a}", "14:1": "Dos", "14:2": "Tres"}
    comillas = '[{"id": "14:0", "output": "Uno"}, {"id": "14:1", "output": "el "dos""}, {"id": "14:2", "output": "Tres"}]'
    assert scanned.leer_traducciones(comillas, paginas) == {"14:0": "Uno", "14:2": "Tres"}
    envuelta = json.dumps({"items": [{"id": "14:0", "output": "Uno"}]})
    assert scanned.leer_traducciones(envuelta, paginas) == {"14:0": "Uno"}


def _con_texto(*textos: tuple[tuple[float, float], str], barra: pymupdf.Rect | None = None):
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=400, height=200)
        color = (0, 0, 0)
        if barra is not None:
            pagina.draw_rect(barra, color=None, fill=(0, 0, 0))
            color = (1, 1, 1)
        for punto, texto in textos:
            pagina.insert_text(punto, texto, fontsize=40, color=color)
        return scanned._imagen(pagina)


def test_un_rotulo_leido_a_medias_se_reconoce():
    """«HOW TO PLAY»: el OCR lee «HOW TO» y traducirlo dejaría «CÓMO JUGAR PLAY»."""
    imagen = _con_texto(((20, 100), "HOW TO PLAY"))
    ancho = pymupdf.get_text_length("HOW TO", fontsize=40)
    medio = Linea((20.0, 68.0, 20.0 + ancho, 110.0), "HOW TO")
    entero = Linea((20.0, 68.0, 20.0 + pymupdf.get_text_length("HOW TO PLAY", fontsize=40), 110.0), "HOW TO PLAY")
    resto = Linea((medio.caja[2], 68.0, entero.caja[2], 110.0), "PLAY")
    assert scanned.extension(imagen, medio)[1] > entero.caja[2] - 20  # las letras llegan hasta el final de «PLAY»
    assert scanned.extension(imagen, entero) == (entero.caja[0], entero.caja[2])
    assert scanned.extension(imagen, medio, [resto]) == (medio.caja[0], medio.caja[2])  # la otra mitad sí se ha leído


def test_el_borde_de_una_barra_no_es_una_letra_cortada():
    ancho = pymupdf.get_text_length("WHITE STAR", fontsize=40)
    imagen = _con_texto(((60, 100), "WHITE STAR"), barra=pymupdf.Rect(50, 60, 70 + ancho, 118))
    assert scanned.extension(imagen, Linea((60.0, 68.0, 60.0 + ancho, 110.0), "WHITE STAR")) == (60.0, 60.0 + ancho)


def test_las_referencias_de_pagina_se_quedan_como_estan():
    lineas = [Linea((40.0, 100.0, 90.0, 112.0), "Pg 11 Pg 16"), Linea((40.0, 200.0, 140.0, 212.0), "Zone three (page 25)")]
    assert [p.texto for p in scanned.parrafos(lineas)] == ["Zone three (page 25)"]


def test_un_rotulo_se_borra_con_sus_trazos_claros():
    """Los títulos grandes llevan sombras y trazos finos claros que quedaban como fantasmas."""
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=300, height=200)
        pagina.insert_text((20, 100), "S", fontsize=60, color=(0, 0, 0))
        pagina.insert_text((80, 100), "ECTIONS", fontsize=60, color=(0.85, 0.85, 0.85))
        limpia = scanned.borrar_texto(scanned._imagen(pagina), [(40, 100, 700, 240)])
    assert limpia.min() > 240


def test_glifos_de_iconos_formulas_y_la_palabra_de_un_icono():
    lineas = [Linea((82.0, 754.0, 128.0, 773.0), "←O→"), Linea((98.0, 742.0, 114.0, 757.0), "个"),
              Linea((40.0, 300.0, 90.0, 312.0), "Qx2"),
              Linea((34.0, 434.0, 56.0, 450.0), "HUB"),
              Linea((36.0, 458.0, 252.0, 471.0), "The influence points awarded to players for having")]
    assert [p.texto for p in scanned.parrafos(lineas)] == ["HUB", "The influence points awarded to players for having"]


def test_un_letrero_inclinado_de_una_ilustracion_no_se_toca():
    cajas = [[[0, 0], [200, 2], [200, 40], [0, 40]], [[0, 60], [200, 128], [190, 160], [0, 100]]]
    motor = lambda _png: SimpleNamespace(boxes=cajas, txts=["Setup", "NEAR EARTH"], scores=[0.99, 0.99])  # noqa: E731
    with pymupdf.open() as doc:
        assert [ln.texto for ln in scanned.leer(doc.new_page(), motor)] == ["Setup"]


def test_un_rotulo_leido_en_trozos_se_queda_entero():
    imagen = _con_texto(((20, 100), "ACTIONS"))
    lineas = [Linea((40.0, 68.0, 90.0, 110.0), "CT"), Linea((92.0, 68.0, 190.0, 110.0), "TIONS")]
    lineas += [Linea((20.0, 150.0 + 12 * i, 300.0, 160.0 + 12 * i), "body text line") for i in range(6)]
    assert [ln.texto for ln in scanned._sin_rotulos_cortados(imagen, lineas)] == ["body text line"] * 6


def test_una_linea_a_dos_colores_se_borra_entera():
    """Sobre azul oscuro, «THE» en negro y «PARTY» en rojo: solo se borraba lo que más contrastaba."""
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=300, height=100)
        pagina.draw_rect(pagina.rect, color=None, fill=(0.04, 0.16, 0.24))
        pagina.insert_text((20, 50), "THE", fontsize=20, color=(0, 0, 0))
        pagina.insert_text((90, 50), "WORKERS", fontsize=20, color=(1, 0.2, 0.2))
        limpia = scanned.borrar_texto(scanned._imagen(pagina), [(36, 64, 420, 112)])
    fondo = limpia[10, 10].astype(int)
    assert abs(limpia[64:112, 36:420].astype(int) - fondo).max() < 30


def test_referencias_con_el_icono_pegado():
    lineas = [Linea((40.0, 100.0 + 20 * i, 90.0, 112.0 + 20 * i), t) for i, t in enumerate(["iPg", "ìPg26", "Pg 19 Pg"])]
    assert scanned.parrafos(lineas) == []


def test_lo_que_vuelve_igual_conserva_su_imagen_original():
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=300, height=200)
        pagina.insert_text((40, 60), "Neptune", fontsize=14)
        nuevo = scanned.rehacer_pagina(pagina, [Parrafo((40, 48, 100, 64), "Neptune", 14.0, [(40, 48, 100, 64)])], ["Neptune"])
        with nuevo:
            assert not nuevo[0].get_text().strip()


def test_el_texto_no_se_mete_en_el_de_abajo_aunque_las_cajas_se_toquen():
    largo = Parrafo((412, 699, 768, 759), "A long closing paragraph", 13.0, [(412, 699, 768, 712)] * 5)
    aviso = Parrafo((608, 754, 781, 770), "continued on the following page...", 14.0, [(608, 754, 781, 770)])
    assert scanned.hueco_disponible(largo, [largo, aviso], pymupdf.Rect(0, 0, 822, 822)).y1 <= 754


def test_la_traduccion_rodea_el_icono_como_el_original():
    lineas = [(90.0, 40.0 + 14 * i, 280.0, 52.0 + 14 * i) for i in range(3)]
    lineas += [(20.0, 40.0 + 14 * i, 280.0, 52.0 + 14 * i) for i in range(3, 6)]
    par = Parrafo((20.0, 40.0, 280.0, 122.0), "Text wrapping around an icon", 12.0, lineas)
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=300, height=200)
        with scanned.rehacer_pagina(pagina, [par], ["Texto que rodea un icono, más largo que el original. " * 4]) as nuevo:
            palabras = nuevo[0].get_text("words")
    assert palabras
    assert not [p for p in palabras if p[1] < 76 and p[0] < 89]  # nada encima del icono
    assert [p for p in palabras if p[1] > 84 and p[0] < 40]  # debajo se usa todo el ancho


def test_un_campo_suelto_no_se_funde_con_su_descripcion():
    lineas = [Linea((20.0, 40.0, 121.0, 52.0), "Location: The Moon"),
              Linea((20.0, 53.0, 366.0, 65.0), "Helium 3 is an abundant substance in our solar system")]
    assert [p.texto for p in scanned.parrafos(lineas)] == [lineas[0].texto, lineas[1].texto]


def test_la_peticion_avisa_de_que_la_sigla_de_la_ia_se_lee_mal():
    pagina = PaginaEscaneada(1, [Parrafo((0, 0, 10, 10), "The Al players draw workers", 10.0, [(0, 0, 10, 10)])])
    peticion = scanned.prompt_traduccion([pagina], "Spanish")
    assert "«AI»" in peticion and "acronym in Spanish" in peticion


def test_la_traduccion_no_pasa_sobre_el_dibujo_de_la_derecha():
    lineas = [(20.0, 40.0 + 14 * i, 280.0, 52.0 + 14 * i) for i in range(3)]
    lineas += [(20.0, 40.0 + 14 * i, 110.0, 52.0 + 14 * i) for i in range(3, 5)]
    par = Parrafo((20.0, 40.0, 280.0, 108.0), "Text with a picture on its right", 12.0, lineas)
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=300, height=200)
        with scanned.rehacer_pagina(pagina, [par], ["Texto con un dibujo a la derecha, más largo que antes. " * 4]) as nuevo:
            palabras = nuevo[0].get_text("words")
    assert [p for p in palabras if p[1] > 84]
    assert not [p for p in palabras if p[1] > 84 and p[2] > 114]  # nada encima del dibujo


def test_el_final_de_frase_que_es_un_numero_va_con_su_parrafo():
    lineas = [Linea((20.0, 40.0, 200.0, 52.0), "Read the instructions on page"), Linea((20.0, 53.0, 40.0, 65.0), "39.")]
    assert [p.texto for p in scanned.parrafos(lineas)] == ["Read the instructions on page 39."]


def test_la_traduccion_no_pasa_bajo_un_codigo_junto_al_ultimo_renglon():
    lineas = [(20.0, 40.0 + 14 * i, 280.0, 52.0 + 14 * i) for i in range(3)] + [(20.0, 82.0, 180.0, 94.0)]
    par = Parrafo((20.0, 40.0, 280.0, 94.0), "Text with a QR code beside its last line", 12.0, lineas)
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=300, height=200)
        pagina.draw_rect(pymupdf.Rect(230, 82, 280, 130), fill=(0, 0, 0))
        with scanned.rehacer_pagina(pagina, [par], ["Texto con un código junto al último renglón, más largo. " * 4]) as nuevo:
            palabras = nuevo[0].get_text("words")
    assert not [p for p in palabras if p[3] > 86 and p[2] > 230]


def test_un_rotulo_a_medias_se_sustituye_por_el_entero_si_se_consigue_leer():
    imagen = _con_texto(((20, 100), "HOW TO PLAY"))
    ancho = pymupdf.get_text_length("HOW TO", fontsize=40)
    cuerpo = [Linea((20.0, 150.0 + 14 * i, 200.0, 162.0 + 14 * i), "body text line") for i in range(3)]
    pedidas = []

    def releer(caja, trozos):
        pedidas.append((caja, trozos))
        return "HOW TO PLAY"

    lineas = scanned._sin_rotulos_cortados(imagen, [Linea((20.0, 68.0, 20.0 + ancho, 110.0), "HOW TO"), *cuerpo], releer)
    assert [ln.texto for ln in lineas] == ["body text line"] * 3 + ["HOW TO PLAY"]
    assert pedidas[0][1] == ["HOW TO"] and pedidas[0][0][2] > 20 + ancho + 80  # el recorte llega hasta «PLAY»


@pytest.mark.parametrize(("leido", "puntuacion", "esperado"), [
    ("HOW TO PLAY", 0.99, "HOW TO PLAY"),
    ("HOW TO PLAY", 0.5, None),  # reconocido con dudas
    ("SOMETHING ELSE", 0.99, None),  # no contiene lo que ya se había leído
    ("HOW TO", 0.99, "HOW TO"),  # lo confirma: no estaba cortado
    ("HOW TO", 0.92, None),  # ni añade nada ni lo confirma con claridad
])
def test_la_relectura_de_un_rotulo_solo_vale_si_completa_lo_leido(leido, puntuacion, esperado):
    class Resultado:
        boxes = [[(0, 0), (100, 0), (100, 40), (0, 40)]]
        txts = [leido]
        scores = [puntuacion]

    with pymupdf.open() as doc:
        assert scanned.releer_rotulo(doc.new_page(), lambda _png, **_: Resultado(), (20, 20, 200, 60), ["HOW TO"]) == esperado


def test_una_pagina_de_componentes_o_iconos_tiene_texto_que_traducir():
    etiquetas = ["CREDITS", "Page 13", "PILOT", "OUTPOST", "Pages 12", "BASE", "Page 14", "MINING", "HUBS", "NEDS"] * 3
    frases = ["Use this page to look up information quickly and find each icon"] * 10
    assert scanned.es_pagina_de_texto(_lineas(etiquetas + frases))


def test_un_aviso_a_toda_pagina_se_traduce_y_una_portada_no():
    assert scanned.es_pagina_de_texto(_lineas(["STOP! DON'T READ", "ANY FURTHER", "UNTIL INSTRUCTED", "TO DO SO!", "24"]))
    assert not scanned.es_pagina_de_texto(_lineas(["AR", "175", "LEGAOY", "COGITO", "ERGO MEEPLE"]))
    assert not scanned.es_pagina_de_texto(_lineas(["CRYPT OF THE", "DEVIL LICH", "GOODMAN GAMES",
                                                   "A VICIOUS DCC RPG DUNGEON CRAWL!"]))


def test_de_un_titulo_que_no_se_lee_entero_no_se_traduce_ninguna_pieza():
    imagen = _con_texto(((20, 100), "BOX CONTENTS"))
    ancho = pymupdf.get_text_length("BOX", fontsize=40)
    inicio = 20 + pymupdf.get_text_length("BOX ", fontsize=40)
    fin = 20 + pymupdf.get_text_length("BOX CONT", fontsize=40)
    cuerpo = [Linea((20.0, 150.0 + 14 * i, 200.0, 162.0 + 14 * i), "body text line") for i in range(3)]
    lineas = [Linea((20.0, 68.0, 20.0 + ancho, 110.0), "BOX"), Linea((inicio, 68.0, fin, 110.0), "CONT"), *cuerpo]
    assert [ln.texto for ln in scanned._sin_rotulos_cortados(imagen, lineas, lambda _caja, _trozos: None)] == ["body text line"] * 3


def test_las_flechas_de_un_icono_no_se_traducen_con_el_renglon():
    lineas = [Linea((88.0, 40.0, 700.0, 54.0), "Whenever you move a worker you may switch the tokens"),
              Linea((42.0, 54.0, 700.0, 71.0), "O→worker from a HUB to another HUB")]
    [par] = scanned.parrafos(lineas)
    assert par.texto.endswith("tokens worker from a HUB to another HUB")
    assert par.lineas[1][0] == 88.0


@pytest.mark.parametrize(("leido", "puntuacion", "esperado"), [
    ("And would suffice", 0.98, "And would suffice"),
    ("And would suffice", 0.7, "Andf d fce"),
    ("Robert Frost", 0.99, "Andf d fce"),  # no se parece a lo que había
])
def test_un_renglon_dudoso_solo_cambia_si_la_nueva_lectura_es_clara_y_parecida(leido, puntuacion, esperado):
    class Resultado:
        boxes = [[(0, 0), (100, 0), (100, 40), (0, 40)]]
        txts = [leido]
        scores = [puntuacion]

    with pymupdf.open() as doc:
        assert scanned.releer_renglon(doc.new_page(), lambda _png, **_: Resultado(), (20, 20, 120, 40), "Andf d fce") == esperado


def test_el_texto_no_crece_sobre_una_flecha():
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=400, height=200)
        pagina.draw_rect(pymupdf.Rect(150, 66, 162, 90), fill=(0, 0, 0))
        limpia = scanned._imagen(pagina)
    par = Parrafo((20.0, 40.0, 380.0, 64.0), "Two lines of text over an arrow", 12.0, [(20.0, 40.0, 380.0, 52.0)] * 2)
    assert scanned.hueco_disponible(par, [par], pymupdf.Rect(0, 0, 400, 200), limpia).y1 <= 66


def test_lo_que_el_ocr_saca_de_un_dibujo_no_se_traduce():
    lineas = [Linea((40.0, 40.0, 300.0, 52.0), "A real line of text to translate"),
              Linea((522.0, 100.0, 548.0, 160.0), "SOLAR SOLAR"),  # en vertical
              Linea((40.0, 200.0, 200.0, 212.0), "¿vics ics ics ics ics"),
              Linea((40.0, 300.0, 90.0, 312.0), "大HUB")]
    assert [p.texto for p in scanned.parrafos(lineas)] == ["A real line of text to translate"]


def test_un_manual_en_chino_conserva_sus_lineas():
    lineas = [Linea((40.0, 40.0 + 40 * i, 300.0, 52.0 + 40 * i), "这是一行需要翻译的文字") for i in range(3)]
    assert len(scanned.parrafos(lineas)) == 3
    vertical = [Linea((500.0, 40.0, 514.0, 300.0), "这是一行竖排的文字")]
    assert [p.texto for p in scanned.parrafos(vertical)] == ["这是一行竖排的文字"]


def test_un_rotulo_que_resulta_estar_entero_se_queda_como_estaba():
    imagen = _con_texto(((20, 100), "HOW TO PLAY"))
    ancho = pymupdf.get_text_length("HOW TO", fontsize=40)
    cuerpo = [Linea((20.0, 150.0 + 14 * i, 200.0, 162.0 + 14 * i), "body text line") for i in range(3)]
    rotulo = Linea((20.0, 68.0, 20.0 + ancho, 110.0), "HOW TO")
    lineas = scanned._sin_rotulos_cortados(imagen, [rotulo, *cuerpo], lambda _caja, _trozos: "HOW TO")
    assert [(ln.texto, ln.caja) for ln in lineas] == [(ln.texto, ln.caja) for ln in [rotulo, *cuerpo]]


def test_releer_un_renglon_no_deja_al_ocr_sin_deteccion():
    """RapidOCR se queda con las opciones de la última llamada: la página siguiente saldría sin detectar."""
    class Motor:
        use_det = use_cls = True

        def __call__(self, _png, **ajustes):
            self.update_params(**ajustes)
            return None

        def update_params(self, **ajustes):
            for nombre, valor in ajustes.items():
                setattr(self, nombre, valor)

    motor = Motor()
    with pymupdf.open() as doc:
        pagina = doc.new_page()
        assert scanned.releer_renglon(pagina, motor, (20, 20, 120, 40), "Andf d fce") == "Andf d fce"
        assert scanned.releer_rotulo(pagina, motor, (20, 20, 200, 60), ["HOW TO"]) is None
    assert motor.use_det and motor.use_cls


def test_una_referencia_de_pagina_no_se_relee_como_titulo():
    def motor(_png, **_):
        raise AssertionError("no hace falta leer nada")

    with pymupdf.open() as doc:
        assert scanned.releer_rotulo(doc.new_page(), motor, (20, 20, 200, 60), ["Pg 11", "Pg 16"]) is None


@pytest.mark.parametrize(("leido", "trozos", "esperado"), [
    ("ZONE 4", ["ZONE"], "ZONE 4"),  # algo añadido al final
    ("ACTONS", ["CT", "TIONS"], "ACTONS"),  # las piezas unidas, con una letra perdida
    ("QHENSLER", ["HENSLER"], None),  # un icono pegado delante no completa nada
])
def test_una_lectura_clara_con_poco_nuevo(leido, trozos, esperado):
    class Resultado:
        txts = [leido]
        scores = [0.99]

    with pymupdf.open() as doc:
        assert scanned.releer_rotulo(doc.new_page(), lambda _png, **_: Resultado(), (20, 20, 200, 60), trozos) == esperado


def test_el_texto_de_una_etiqueta_no_invade_a_la_de_al_lado_aunque_sus_cajas_se_pisen():
    icono = Parrafo((248, 708, 312, 750), "HUB", 42.0, [(248, 708, 312, 750)])
    etiqueta = Parrafo((310, 714, 397, 747), "HUBS Pages 12 and 15", 11.0, [(310, 714, 397, 730), (320, 732, 390, 747)])
    hueco = scanned.hueco_disponible(icono, [icono, etiqueta], pymupdf.Rect(0, 0, 822, 822))
    assert hueco.x1 <= 312


def test_una_palabra_repetida_en_un_dibujo_no_se_compone_encima():
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=300, height=200)
        pagina.insert_text((40, 60), "SOSO SOSOSOLAR", fontsize=14)
        par = Parrafo((40, 48, 160, 64), "SOSO SOSOSOLAR", 14.0, [(40, 48, 160, 64)])
        with scanned.rehacer_pagina(pagina, [par], ["SOLAR SOLAR"]) as nuevo:
            assert not nuevo[0].get_text().strip()


def test_un_renglon_leido_con_poca_confianza_se_vuelve_a_leer_a_solas():
    class Resultado:
        def __init__(self, texto, puntuacion):
            self.boxes = [[(80, 80), (560, 80), (560, 140), (80, 140)]]
            self.txts, self.scores = [texto], [puntuacion]

    def motor(_png, use_det=True, **_):
        return Resultado("DYSON SWARM", 0.97) if use_det is False else Resultado("DYVMSNOSXM", 0.85)

    with pymupdf.open() as doc:
        [linea] = scanned.leer(doc.new_page(width=400, height=200), motor)
    assert linea.texto == "DYSON SWARM"


class _LecturaDeHueco:
    def __init__(self, texto, puntuacion):
        self.boxes = [[(0, 0), (100, 0), (100, 20), (0, 20)]]
        self.txts, self.scores = [texto], [puntuacion]


@pytest.mark.parametrize(("leido", "puntuacion", "esperado"), [
    ("ACTION", 0.99, ["MOVE", "ACTION", "Page 11"]),
    ("ACTION", 0.7, ["MOVE", "Page 11"]),  # sin claridad no se añade nada
    ("", 0.0, ["MOVE", "Page 11"]),  # un hueco sin letras
    ("I|", 0.99, ["MOVE", "Page 11"]),  # ni letras sueltas
])
def test_la_palabra_que_el_ocr_se_salta_entre_dos_etiquetas_se_lee_en_el_hueco(leido, puntuacion, esperado):
    lineas = [Linea((336.0, 287.0, 382.0, 302.0), "MOVE"), Linea((334.0, 320.0, 380.0, 335.0), "Page 11")]
    with pymupdf.open() as doc:
        pagina = doc.new_page(width=500, height=400)
        hechas = scanned.completar_huecos(pagina, lambda _png, **_: _LecturaDeHueco(leido, puntuacion), lineas)
    assert [ln.texto for ln in sorted(hechas, key=lambda ln: ln.caja[1])] == esperado


def test_entre_un_parrafo_y_el_siguiente_no_se_busca_texto():
    lineas = [Linea((40.0, 100.0, 300.0, 112.0), "A long first paragraph that goes on and on and on"),
              Linea((40.0, 128.0, 300.0, 140.0), "Another long paragraph that goes on and on and on")]
    with pymupdf.open() as doc:
        hechas = scanned.completar_huecos(doc.new_page(width=500, height=400),
                                          lambda _png, **_: _LecturaDeHueco("ACTION", 0.99), lineas)
    assert hechas == lineas

