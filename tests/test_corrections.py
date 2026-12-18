"""Corregir a mano un párrafo del PDF traducido (sin gastar cuota)."""

from __future__ import annotations

import pymupdf
import pytest

from pylore import corrections as C


# ─── Saneado del HTML del editor ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("entrada, salida", [
    ("Texto <i>cursiva</i> y <b>negrita</b>", "Texto <i>cursiva</i> y <b>negrita</b>"),
    ("<em>a</em> <strong>b</strong>", "<i>a</i> <b>b</b>"),
    ('<span style="font-style: italic">a</span><span style="font-weight:700">b</span>', "<i>a</i><b>b</b>"),
    ("<div>uno</div><div>dos<br>tres</div>", "uno<br>dos<br>tres"),
    ("uno<br>dos", "uno<br>dos"),
    ("uno\ndos\r\ntres", "uno<br>dos<br>tres"),  # así llega un salto de línea desde un campo con pre-wrap
    ("<div>uno<br></div><div>dos</div>", "uno<br>dos"),  # el <br> de cierre de Chrome no añade otra línea
    ("<div>uno</div><div><br></div><div>dos</div>", "uno<br><br>dos"),  # una línea en blanco sí se conserva
    ("<br><br>uno<br><br><br><br>dos<br>", "uno<br><br>dos"),
    ('antes <span style="font-size: 14px">grande</span> y <font style="font-size:200px">enorme</font>',
     'antes <span style="font-size:14px">grande</span> y <span style="font-size:96px">enorme</span>'),
    ('<span style="font-size:1px">mínima</span>', '<span style="font-size:4px">mínima</span>'),
    ("<script>alert(1)</script>hola", "alert(1)hola"),  # la etiqueta fuera; el texto queda escapado e inofensivo
    ('<a href="javascript:x" onclick="y">enlace</a>', "enlace"),
    ("a &lt;b&gt; &amp; c", "a &lt;b&gt; &amp; c"),
    ("<i>sin cerrar", "<i>sin cerrar</i>"),
    ("<i></i>vacía<b> </b>", "vacía"),
    ("<i>a</i><i>b</i>", "<i>ab</i>"),
    ("nota<sup>1</sup>", "nota<sup>1</sup>"),
    ("a b\x07c\n\n d", "a bc<br><br>d"),  # los saltos de línea del campo se conservan
    ("", ""),
])
def test_sanear(entrada, salida):
    assert C.sanear(entrada) == salida


def test_sanear_nunca_deja_etiquetas_extranas():
    raro = '<img src=x onerror=alert(1)><iframe></iframe><style>p{}</style><svg><g/></svg>texto'
    limpio = C.sanear(raro)
    assert "<" not in limpio.replace("&lt;", "")
    assert limpio.endswith("texto")


# ─── PDF de prueba con dos párrafos y una ilustración ─────────────────────────────────────────
def _pdf(tmp_path, nombre="m.pdf"):
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_textbox(pymupdf.Rect(50, 60, 300, 140), "Primer párrafo de la traducción con varias palabras para ocupar dos o tres líneas.",
                     fontsize=10, fontname="tiro")
    p.insert_textbox(pymupdf.Rect(50, 300, 300, 360), "Segundo párrafo, más abajo, que no debe tocarse.", fontsize=10, fontname="tiro")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
    pix.set_rect(pix.irect, (10, 120, 200))
    p.insert_image(pymupdf.Rect(350, 60, 500, 210), pixmap=pix)
    ruta = tmp_path / nombre
    doc.save(ruta)
    return ruta


def test_parrafos_de_la_pagina(tmp_path):
    datos = C.parrafos(_pdf(tmp_path), 1)
    assert (datos["ancho"], datos["alto"]) == (595, 842)
    textos = [C.texto_plano(p["html"]) for p in datos["parrafos"]]
    assert textos[0].startswith("Primer párrafo") and textos[1].startswith("Segundo párrafo")
    x0, y0, x1, y1 = datos["parrafos"][0]["caja"]
    assert 45 < x0 < 60 and 55 < y0 < 75 and x1 <= 300 and y1 < 300
    with pytest.raises(ValueError):
        C.parrafos(_pdf(tmp_path, "otra.pdf"), 2)


def test_corregir_sustituye_solo_ese_parrafo(tmp_path):
    pdf = _pdf(tmp_path)
    primero = C.parrafos(pdf, 1)["parrafos"][0]
    r = C.corregir(pdf, 1, primero["caja"], "Texto <i>corregido</i> a mano.")
    assert r["html"] == "Texto <i>corregido</i> a mano." and r["tamano"] > 0
    with pymupdf.open(pdf) as d:
        texto = d[0].get_text()
        assert "corregido a mano" in texto and "Primer párrafo" not in texto
        assert "Segundo párrafo, más abajo, que no debe tocarse." in " ".join(texto.split())
        assert len(d[0].get_images()) == 1  # la ilustración sigue ahí


def test_texto_largo_aprovecha_el_hueco_o_reduce_la_letra(tmp_path):
    pdf = _pdf(tmp_path)
    primero = C.parrafos(pdf, 1)["parrafos"][0]
    largo = "Una frase bastante más larga que la original. " * 8
    r = C.corregir(pdf, 1, primero["caja"], largo)
    with pymupdf.open(pdf) as d:
        texto = " ".join(d[0].get_text().split())
        assert texto.count("Una frase bastante más larga") == 8
        bloques = [b for b in d[0].get_text("dict")["blocks"] if b.get("type") == 0]
        segundo = next(b for b in bloques if "Segundo" in "".join(s["text"] for ln in b["lines"] for s in ln["spans"]))
        corregido = [b for b in bloques if b is not segundo]
        # no pisa el párrafo de debajo
        assert all(b["bbox"][3] <= segundo["bbox"][1] + 1 for b in corregido)
    assert r["tamano"] <= primero["tamano"] + 0.01


def test_texto_que_no_cabe_no_toca_el_pdf(tmp_path):
    pdf = _pdf(tmp_path)
    antes = pdf.read_bytes()
    primero = C.parrafos(pdf, 1)["parrafos"][0]
    with pytest.raises(C.TextoNoCabe):
        C.corregir(pdf, 1, primero["caja"], "palabra " * 600)
    assert pdf.read_bytes() == antes


def test_parrafo_que_ya_no_esta(tmp_path):
    pdf = _pdf(tmp_path)
    with pytest.raises(ValueError):
        C.corregir(pdf, 1, [400, 600, 500, 700], "nada")
    with pytest.raises(ValueError):
        C.corregir(pdf, 3, [50, 60, 300, 140], "nada")


def test_texto_demasiado_largo(tmp_path):
    with pytest.raises(ValueError):
        C.corregir(_pdf(tmp_path), 1, [50, 60, 300, 140], "x" * (C.LARGO_MAXIMO + 1))


def test_parrafo_vacio_lo_borra(tmp_path):
    pdf = _pdf(tmp_path)
    primero = C.parrafos(pdf, 1)["parrafos"][0]
    C.corregir(pdf, 1, primero["caja"], "<i> </i>")
    with pymupdf.open(pdf) as d:
        assert "Primer" not in d[0].get_text() and "Segundo" in d[0].get_text()


# ─── Bilingüe ─────────────────────────────────────────────────────────────────────────────────
def _original(tmp_path, n=3):
    doc = pymupdf.open()
    for i in range(1, n + 1):
        doc.new_page(width=595, height=842).insert_text((50, 80), f"Original page {i}", fontsize=12)
    ruta = tmp_path / "o.pdf"
    doc.save(ruta)
    return ruta


def _mono(tmp_path, n=3):
    doc = pymupdf.open()
    for i in range(1, n + 1):
        doc.new_page(width=595, height=842).insert_text((50, 80), f"Pagina traducida {i} corregida", fontsize=12)
    ruta = tmp_path / "t.pdf"
    doc.save(ruta)
    return ruta


@pytest.mark.parametrize("primero", [False, True])
def test_rehacer_bilingue_lado_a_lado(tmp_path, primero):
    original, mono = _original(tmp_path), _mono(tmp_path)
    doc = pymupdf.open()
    for i in (2, 3):  # bilingüe de las páginas 2 y 3, con un marcador
        doc.new_page(width=1190, height=842).insert_text((50, 80), f"vieja {i}")
    doc.set_toc([[1, "Capítulo", 1], [1, "Otro", 2]])
    bil = tmp_path / "b.pdf"
    doc.save(bil)
    assert C.rehacer_bilingue(bil, original, mono, 3, [2, 3], traduccion_primero=primero)
    with pymupdf.open(bil) as d:
        assert d.page_count == 2 and d[1].rect.width == 1190
        assert "vieja 2" in d[0].get_text() and "vieja 3" not in d[1].get_text()
        izquierda = d[1].get_text(clip=pymupdf.Rect(0, 0, 595, 842))
        derecha = d[1].get_text(clip=pymupdf.Rect(595, 0, 1190, 842))
        if primero:
            assert "traducida 3" in izquierda and "Original page 3" in derecha
        else:
            assert "Original page 3" in izquierda and "traducida 3" in derecha
        assert [x[1] for x in d.get_toc()] == ["Capítulo", "Otro"]


@pytest.mark.parametrize("primero", [False, True])
def test_rehacer_bilingue_paginas_alternas(tmp_path, primero):
    original, mono = _original(tmp_path), _mono(tmp_path)
    doc = pymupdf.open()
    for i in (1, 2):
        for lado in (("trad", "orig") if primero else ("orig", "trad")):
            doc.new_page(width=595, height=842).insert_text((50, 80), f"{lado} {i}")
    bil = tmp_path / "b.pdf"
    doc.save(bil)
    assert C.rehacer_bilingue(bil, original, mono, 2, [1, 2], traduccion_primero=primero)
    with pymupdf.open(bil) as d:
        textos = [p.get_text() for p in d]
        assert d.page_count == 4
        i = 2 if primero else 3
        assert "traducida 2" in textos[i] and all("trad 2" not in x for x in textos)
        assert sum("traducida" in x for x in textos) == 1


def test_rehacer_bilingue_diseno_desconocido(tmp_path):
    original, mono = _original(tmp_path), _mono(tmp_path)
    doc = pymupdf.open()
    doc.new_page()
    bil = tmp_path / "b.pdf"
    doc.save(bil)
    antes = bil.read_bytes()
    assert not C.rehacer_bilingue(bil, original, mono, 2, [1, 2, 3])
    assert not C.rehacer_bilingue(bil, original, mono, 9, [1, 2, 3])
    assert bil.read_bytes() == antes


# ─── Formato y vista previa ───────────────────────────────────────────────────────────────────
def test_los_parrafos_dicen_con_que_letra_color_y_alineacion_estan_escritos(tmp_path):
    primero = C.parrafos(_pdf(tmp_path), 1)["parrafos"][0]
    assert primero["familia"] in C.FAMILIAS and primero["alineacion"] in C.ALINEACIONES
    assert len(primero["color"]) == 7 and primero["color"].startswith("#")


def test_el_formato_elegido_se_aplica_al_parrafo(tmp_path):
    pdf = _pdf(tmp_path)
    primero = C.parrafos(pdf, 1)["parrafos"][0]
    formato = C.Formato.de_datos({"familia": "Sans", "tamano": 14, "color": "#aa0000", "alineacion": "center"})
    r = C.corregir(pdf, 1, primero["caja"], "Título corregido", formato)
    assert r["tamano"] == 14
    with pymupdf.open(pdf) as d:
        span = next(s for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"] if "Título" in s["text"])
    assert round(span["size"]) == 14 and span["color"] == 0xAA0000 and "Sans" in span["font"]


def test_un_tamano_que_no_cabe_se_dice_y_no_toca_el_pdf(tmp_path):
    pdf = _pdf(tmp_path)
    antes = pdf.read_bytes()
    caja = C.parrafos(pdf, 1)["parrafos"][0]["caja"]
    with pytest.raises(C.TamanoNoCabe):
        C.corregir(pdf, 1, caja, "palabra " * 500, C.Formato(tamano=90))
    assert pdf.read_bytes() == antes


@pytest.mark.parametrize("datos", [{"familia": "Comic"}, {"tamano": 2}, {"tamano": "grande"}, {"color": "rojo"},
                                    {"alineacion": "abajo"}, "texto"])
def test_un_formato_no_valido_se_rechaza(datos):
    with pytest.raises(ValueError):
        C.Formato.de_datos(datos)


def test_la_vista_previa_no_guarda_y_es_igual_a_lo_que_se_guarda(tmp_path):
    pdf = _pdf(tmp_path)
    caja = C.parrafos(pdf, 1)["parrafos"][0]["caja"]
    formato = C.Formato(familia="Serif", tamano=12, color=0x112233)
    antes = pdf.read_bytes()
    png, tamano = C.vista_previa(pdf, 1, caja, "Texto <b>nuevo</b> de prueba", formato)
    assert pdf.read_bytes() == antes and png.startswith(b"\x89PNG") and tamano == 12
    C.corregir(pdf, 1, caja, "Texto <b>nuevo</b> de prueba", formato)
    previo = pymupdf.Pixmap(png)
    x0, y0 = caja[0] - 6, caja[1] - 6  # la imagen empieza en la esquina del párrafo, con 6 puntos de margen
    with pymupdf.open(pdf) as d:
        guardado = d[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=pymupdf.Rect(x0, y0, x0 + previo.width / 2, y0 + previo.height / 2),
                                   alpha=False)
    assert (guardado.width, guardado.height) == (previo.width, previo.height)
    assert guardado.samples == previo.samples  # píxel a píxel


# ─── Texto justificado con huecos grandes: MuPDF lo devuelve palabra a palabra ────────────────
def _pdf_justificado(tmp_path):
    from pylore.engine import layout

    doc = pymupdf.open()
    pagina = doc.new_page(width=300, height=300)
    carpeta, css = layout._fuentes_noto("Serif")
    texto = ("Supervivientes aquellos que parecían ser simplemente humanos de aspecto extraño se integraron en la "
             "sociedad la mayoría de los descendientes")
    layout.dibujar_texto(pagina, layout.html_parrafo(texto, 9, 0, css, alineacion="justify"), [pymupdf.Rect(20, 20, 150, 120)], carpeta)
    layout.dibujar_texto(pagina, layout.html_parrafo("Otro párrafo aparte.", 9, 0, css), [pymupdf.Rect(20, 200, 150, 230)], carpeta)
    ruta = tmp_path / "j.pdf"
    doc.save(ruta)
    return ruta


def test_un_parrafo_justificado_no_se_trocea_en_palabras(tmp_path):
    ruta = _pdf_justificado(tmp_path)
    lista = C.parrafos(ruta, 1)["parrafos"]
    assert [p["html"][:12] for p in lista] == ["Supervivient", "Otro párrafo"]  # un recuadro por párrafo, no uno por palabra


def test_corregir_un_parrafo_justificado_deja_un_parrafo_y_no_toca_los_demas(tmp_path):
    ruta = _pdf_justificado(tmp_path)
    caja = C.parrafos(ruta, 1)["parrafos"][0]["caja"]
    C.corregir(ruta, 1, caja, "Texto nuevo para este párrafo justificado, con palabras suficientes para llenar varias líneas del recuadro.")
    lista = C.parrafos(ruta, 1)["parrafos"]  # tras guardar, sigue siendo un solo párrafo (antes salían varios, uno por palabra)
    assert [p["html"][:5] for p in lista if p["caja"][1] < 150] == ["Texto"]
    assert any(p["html"].startswith("Otro párrafo") for p in lista)
    for _ in range(2):  # y se puede volver a corregir sin que se mezcle ni desaparezca nada
        caja = [p for p in C.parrafos(ruta, 1)["parrafos"] if p["caja"][1] < 150][0]["caja"]
        C.corregir(ruta, 1, caja, "Otra versión del texto, también justificada y bastante larga para ocupar el hueco del párrafo.")
    final = C.parrafos(ruta, 1)["parrafos"]
    assert len(final) == 2 and any(p["html"].startswith("Otro párrafo") for p in final)


def test_saltos_de_linea_y_tamanos_de_una_parte_se_escriben_en_el_pdf_y_el_tamano_sobrevive_al_reabrir(tmp_path):
    ruta = _pdf_justificado(tmp_path)
    caja = C.parrafos(ruta, 1)["parrafos"][0]["caja"]
    html = 'Primera línea<br>Segunda con <span style="font-size:16px">GRANDE</span> y más texto para llenar varias líneas del recuadro.'
    C.corregir(ruta, 1, caja, C.sanear(html))
    with pymupdf.open(ruta) as doc:
        tamanos = {round(s["size"]) for b in doc[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]
                   if "GRANDE" in s["text"]}
    assert tamanos == {16}
    reabierto = [p for p in C.parrafos(ruta, 1)["parrafos"] if p["caja"][1] < 150]
    # MuPDF separa en bloques lo que va tras un salto de línea: cada trozo se puede corregir por separado, sin mezclarse
    assert [p["html"][:12] for p in reabierto] == ["Primera líne", "Segunda con "]
    assert '<span style="font-size:16.0px">GRANDE</span>' in reabierto[1]["html"]  # el tamaño de una parte no se pierde al reabrir


# ─── Listas numeradas: cada paso es su propio párrafo ────────────────────────────────────────
def test_los_pasos_de_una_lista_numerada_son_parrafos_distintos(tmp_path):
    from pylore.engine import layout, lists

    doc = pymupdf.open()
    pagina = doc.new_page(width=300, height=300)
    carpeta, css = layout._fuentes_noto("Serif")
    pasos = ["1. Tira las puntuaciones de característica y cambia dos de ellas si lo deseas.",
             "2. Determina tu presagio de nacimiento y la tirada afortunada.",
             "3. Elige un lugar de origen y apunta sus bendiciones y condenas."]
    layout.dibujar_texto(pagina, lists.html_lista(pasos, 9, 0, css), [pymupdf.Rect(20, 20, 150, 200)], carpeta)
    layout.dibujar_texto(pagina, layout.html_parrafo("Un texto cualquiera que sigue a la lista.", 9, 0, css), [pymupdf.Rect(20, 220, 150, 260)], carpeta)
    ruta = tmp_path / "l.pdf"
    doc.save(ruta)
    lista = C.parrafos(ruta, 1)["parrafos"]
    assert [p["html"][:2] for p in lista] == ["1.", "2.", "3.", "Un"]


def test_un_numero_suelto_a_principio_de_linea_no_parte_un_parrafo(tmp_path):
    from pylore.engine import layout

    doc = pymupdf.open()
    pagina = doc.new_page(width=300, height=300)
    carpeta, css = layout._fuentes_noto("Serif")
    texto = "La puerta mide 2 metros y pesa mucho, así que hace falta una tirada de 10. Si falla, el personaje cae al suelo."
    layout.dibujar_texto(pagina, layout.html_parrafo(texto, 9, 0, css), [pymupdf.Rect(20, 20, 120, 120)], carpeta)
    ruta = tmp_path / "n.pdf"
    doc.save(ruta)
    assert len(C.parrafos(ruta, 1)["parrafos"]) == 1
