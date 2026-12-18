"""Tablas con filetes horizontales: se detectan por celdas, se sacan del PDF y se recomponen."""

import json

import pymupdf
import pytest

from pylore.engine import tables as tm

FILAS = [("3 or less", ["The character is lost forever", "in the underworld."]),
         ("4-5", ["The PC rises with a permanent", "loss of 1d3 points."]),
         ("6-7", ["Reroll the occupation."]),
         ("8-9", ["Reroll the luck score."])]


@pytest.fixture
def pdf_con_tabla(tmp_path):
    ruta = tmp_path / "tabla.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=320, height=320)
    p.insert_text((40, 30), "Roll", fontname="tibo", fontsize=10)
    p.insert_text((100, 30), "Result", fontname="tibo", fontsize=10)
    y = 36
    for tirada, lineas in FILAS:
        p.draw_line((40, y), (300, y), width=0.5)
        p.insert_text((40, y + 11), tirada, fontname="tibo", fontsize=10)
        for i, linea in enumerate(lineas):
            p.insert_text((100, y + 11 + i * 12), linea, fontname="tiro", fontsize=10)
        y += 6 + 12 * len(lineas)
    p.insert_text((40, 250), "A normal paragraph after the table.", fontname="tiro", fontsize=10)
    doc.save(ruta)
    return ruta


def test_detecta_celdas(pdf_con_tabla, tmp_path):
    destino = tmp_path / "preparado.pdf"
    ts = tm.preparar(pdf_con_tabla, destino, [1])
    assert len(ts) == 1
    celdas = {(c.fila, c.columna): c.original for c in ts[0].celdas}
    assert celdas[(0, 0)] == "<b>Roll</b>" and celdas[(0, 1)] == "<b>Result</b>"
    assert celdas[(1, 1)] == "The character is lost forever in the underworld."
    assert celdas[(4, 0)] == "<b>8-9</b>" and celdas[(4, 1)] == "Reroll the luck score."  # la última fila, sin filete debajo
    with pymupdf.open(destino) as d:
        texto = d[0].get_text()
        assert len([x for x in d[0].get_drawings() if x["rect"].height < 2]) >= 4  # los filetes se quedan
    assert "Reroll" not in texto and "normal paragraph" in texto
    tm.guardar(ts, tmp_path / "t.json")
    assert tm.cargar(tmp_path / "t.json")[0].celdas == ts[0].celdas
    assert tm.cargar(tmp_path / "no.json") == []


def test_sin_tabla_no_escribe_nada(tmp_path, fabrica_pdf):
    pdf = fabrica_pdf("normal.pdf", ["Un párrafo normal.", "Otro párrafo."])
    assert tm.preparar(pdf, tmp_path / "x.pdf", [1]) == []
    assert not (tmp_path / "x.pdf").exists()


def test_traduce_y_recompone(pdf_con_tabla, tmp_path):
    destino = tmp_path / "preparado.pdf"
    ts = tm.preparar(pdf_con_tabla, destino, [1])
    prompt = tm.prompt_traduccion(ts, "Spanish")
    entradas = json.loads(prompt[prompt.rindex("\n\n") + 2:])
    assert len(entradas) == len(ts[0].celdas)
    salida = {e["id"]: e["input"].replace("Roll", "Tirada").replace("Result", "Resultado") for e in entradas}
    salida.pop(entradas[-1]["id"])  # una celda que el modelo no devuelve se queda en el original
    respuesta = json.dumps([{"id": k, "output": v} for k, v in salida.items()])
    traducciones = tm.leer_traducciones(respuesta, ts)
    assert tm.restaurar(destino, {0: ts}, traducciones) == 1
    with pymupdf.open(destino) as d:
        texto = " ".join(d[0].get_text().split())
    assert "Tirada" in texto and "Resultado" in texto and "Reroll the luck score." in texto
    assert tm.leer_traducciones("nada", ts) == {}


def test_linea_con_dos_columnas_se_parte():
    ln = {"bbox": (67, 316, 581, 334), "spans": [
        {"text": "Knight ", "bbox": (67, 320, 89, 334)},
        {"text": "* Summons", "bbox": (107, 316, 581, 328)}]}
    trozos = tm._partir_por_columnas(ln, [33, 66, 107])
    assert [t["spans"][0]["text"] for t in trozos] == ["Knight ", "* Summons"]
    assert trozos[1]["bbox"][0] == 107


# ─── Tablas de tirada sin filetes ─────────────────────────────────────────────────────────────
TIRADAS = [("1-3", ["Hostile and attacks immediately!"]),
           ("4-6", ["Disturbed. 50% chance of attacking."]),
           ("7-9", ["Neutral, neither hostile nor curious."]),
           ("10-12", ["Unconcerned, has a 50% chance of sporting", "with the PCs. Otherwise ignores them."])]


@pytest.fixture
def pdf_sin_filetes(tmp_path):
    """Tabla 5-2 del manual de Lankhmar: sin líneas, cabecera «Roll d14 | Dragon is…» y una columna de
    texto normal al lado (que no debe entrar en la tabla)."""
    ruta = tmp_path / "tirada.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=612, height=400)
    p.insert_text((37, 40), "Roll d14", fontname="tibo", fontsize=10)
    p.insert_text((82, 40), "Dragon is...", fontname="tibo", fontsize=10)
    y = 70
    for tirada, lineas in TIRADAS:
        p.insert_text((37, y), tirada, fontname="tiro", fontsize=10)
        for i, linea in enumerate(lineas):
            p.insert_text((82, y + i * 12.5), linea, fontname="tiro", fontsize=10)
        y += 34
    for i in range(14):
        p.insert_text((307, 40 + i * 12.7), "The Gods of Lankhmar are jealous and secretive.", fontname="tiro", fontsize=10)
    p.insert_text((37, 260), "Fish-of-the-Air: Init +0; Atk buffet +4 melee.", fontname="tiro", fontsize=10)
    doc.save(ruta)
    return ruta


def test_detecta_tabla_de_tirada_sin_filetes(pdf_sin_filetes, tmp_path):
    ts = tm.preparar(pdf_sin_filetes, tmp_path / "p.pdf", [1])
    assert len(ts) == 1
    celdas = {(c.fila, c.columna): c.original for c in ts[0].celdas}
    assert celdas[(0, 0)] == "<b>Roll d14</b>" and celdas[(0, 1)] == "<b>Dragon is...</b>"
    assert celdas[(1, 0)] == "1-3" and celdas[(4, 0)] == "10-12"
    assert celdas[(4, 1)] == "Unconcerned, has a 50% chance of sporting with the PCs. Otherwise ignores them."
    with pymupdf.open(tmp_path / "p.pdf") as d:
        texto = d[0].get_text()
    assert "Hostile" not in texto  # la tabla la compone PyLore
    assert "Gods of Lankhmar" in texto and "Fish-of-the-Air" in texto  # la otra columna y lo de debajo, no


def test_claves_desordenadas_o_sueltas_no_son_tabla(tmp_path):
    """Números sueltos a principio de línea (una lista numerada, un párrafo con cifras) no son una
    tabla de tirada: hacen falta tres claves crecientes y alineadas, cada una con su texto al lado."""
    ruta = tmp_path / "lista.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=612, height=300)
    for i, (clave, texto) in enumerate([("3", "Third"), ("1", "First"), ("2", "Second"), ("1", "Again")]):
        p.insert_text((40, 40 + i * 30), clave, fontname="tiro", fontsize=10)
        p.insert_text((80, 40 + i * 30), texto, fontname="tiro", fontsize=10)
    doc.save(ruta)
    with pymupdf.open(ruta) as d:
        assert tm.detectar_sin_filetes(d[0], []) == []


def test_celda_con_forma_de_parrafo_no_se_parte_por_frases():
    """Antes, cada frase que acababa a final de línea era otro elemento y cada trozo se ajustaba por su
    cuenta (letras de tamaños distintos y saltos de línea arbitrarios en la pág. 21 de Lankhmar)."""
    def ln(y, texto, x1):
        return {"bbox": (100, y, x1, y + 12), "spans": [{"text": texto, "bbox": (100, y, x1, y + 12)}]}
    lineas = [ln(0, "The caster transfers half of the normal damage to the Target. Any spell", 400),
              ln(11.5, "that would cause damage also causes it. Any other spell results fail.", 398),
              ln(23, "Diminished spell effect if Target makes save.", 300)]
    assert len(tm._elementos(lineas, 400, 300)) == 1
    # Un hueco vertical sí separa (la cita y el párrafo de «General»).
    lineas.append(ln(42, "The caster uses another being as a gateway.", 380))
    assert len(tm._elementos(lineas, 400, 300)) == 2


def test_toda_la_tabla_usa_el_mismo_tamano(pdf_con_tabla, tmp_path):
    preparado = tmp_path / "preparado.pdf"
    ts = tm.preparar(pdf_con_tabla, preparado, [1])
    largo = {tm._id(ts[0], c): c.original + " and much longer text" * (3 if c.fila == 1 and c.columna == 1 else 0)
             for c in ts[0].celdas}
    tm.restaurar(preparado, {0: ts}, largo)
    with pymupdf.open(preparado) as d:
        tamanos = {round(s["size"], 1) for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", [])
                   for s in ln["spans"] if s["text"].strip() and "normal paragraph" not in s["text"]}
    assert len(tamanos) == 1 and tamanos.pop() < 10


# ─── Índices y listas ─────────────────────────────────────────────────────────────────────────
def test_indice_se_traduce_por_entradas_con_puntos_y_numero(tmp_path):
    """Pág. 3 de Lankhmar: BabelDOC juntaba las entradas («…29 El dado de patrón.31») y perdía los puntos."""
    ruta = tmp_path / "indice.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=320, height=300)
    entradas = [("Chapter One: An Overview", "3"), ("The Lands of Nehwon", "4"), ("The People of Nehwon", "7"),
                ("Chapter Two: The Magic", "16")]
    for i, (titulo, n) in enumerate(entradas):
        texto = titulo + "...."
        while pymupdf.get_text_length(texto + "." + f" {n}", fontname="tiro", fontsize=10) < 250:
            texto += "."
        fin = 36 + 250 - pymupdf.get_text_length(f"{texto} {n}", fontname="tiro", fontsize=10)
        p.insert_text((36 + fin - 36, 40 + i * 20), f"{texto} {n}", fontname="tiro", fontsize=10)  # borde derecho alineado
    doc.save(ruta)
    ts = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert len(ts) == 1
    celdas = sorted(ts[0].celdas, key=lambda c: c.fila)
    assert [(c.original, c.numero) for c in celdas] == [(t, n) for t, n in entradas]
    traducciones = {tm._id(ts[0], c): f"Capítulo {c.numero}" for c in celdas}
    tm.restaurar(tmp_path / "p.pdf", {0: ts}, traducciones)
    with pymupdf.open(tmp_path / "p.pdf") as d:
        lineas = [ln for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", [])]
    textos = ["".join(s["text"] for s in ln["spans"]) for ln in lineas]
    assert len(textos) == 4  # una línea por entrada, sin juntarse
    assert all(t.startswith("Capítulo") and "..." in t and t.rstrip().endswith(n) for t, (_, n) in zip(textos, entradas, strict=True))


def _indice_espaciado(ruta, desplazamientos):
    """Índice como el de Crypt of the Devil Lich: puntos espaciados («. . .») y números que no acaban
    exactamente en el mismo punto («…4», «…11», «…102»)."""
    doc = pymupdf.open()
    p = doc.new_page(width=360, height=420)
    entradas = [(f"Chapter {i}: Level {i}", str(n)) for i, n in enumerate((4, 4, 11, 12, 37, 52, 70, 83, 97, 102), 1)]
    for i, ((titulo, n), dx) in enumerate(zip(entradas, desplazamientos, strict=True)):
        texto = titulo + " . . . ."
        while pymupdf.get_text_length(f"{texto} . {n}", fontname="tiro", fontsize=10) < 280:
            texto += " ."
        x = 330 + dx - pymupdf.get_text_length(f"{texto}{n}", fontname="tiro", fontsize=10)
        p.insert_text((x, 40 + i * 32), f"{texto}{n}", fontname="tiro", fontsize=10)
    doc.save(ruta)
    return entradas


def test_indice_con_bordes_desiguales_no_se_parte(tmp_path):
    """Crypt, pág. 4: los números acaban hasta 4 puntos más a un lado o a otro. Antes se ordenaban por
    el borde derecho y el índice se partía: la mitad de las entradas se quedaba sin puntos guía, más
    pequeña y con restos del original."""
    entradas = _indice_espaciado(tmp_path / "i.pdf", [0, 0, 0.9, 0, 0.7, 0, -0.5, -0.1, -2.2, -3.0])
    ts = tm.preparar(tmp_path / "i.pdf", tmp_path / "p.pdf", [1])
    assert len(ts) == 1 and ts[0].tipo == "indice"
    celdas = sorted(ts[0].celdas, key=lambda c: c.fila)
    assert [c.numero for c in celdas] == [n for _, n in entradas]
    assert all(c.guia == ". " and c.fuente == "Times-Roman" for c in celdas)
    with pymupdf.open(tmp_path / "p.pdf") as d:
        assert not d[0].get_text().strip()  # todo el índice sale de la copia que traduce BabelDOC
    tm.restaurar(tmp_path / "p.pdf", {0: ts}, {tm._id(ts[0], c): f"Capítulo {c.numero}" for c in celdas})
    with pymupdf.open(tmp_path / "p.pdf") as d:
        textos = ["".join(s["text"] for s in ln["spans"]) for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", [])]
    assert len(textos) == len(entradas)
    assert all(". . ." in t and t.rstrip().endswith(n) for t, (_, n) in zip(textos, entradas, strict=True))


def test_tabla_se_escribe_con_la_fuente_del_original(tmp_path, monkeypatch):
    """Si la fuente del original (o una parecida) está en el equipo, la tabla se escribe con ella y no en
    Noto; si no hay ninguna, en Noto como antes."""
    from pylore.engine import fonts

    _indice_espaciado(tmp_path / "i.pdf", [0] * 10)
    ts = tm.preparar(tmp_path / "i.pdf", tmp_path / "p.pdf", [1])
    archivo = tmp_path / "parecida.otf"
    archivo.write_bytes(pymupdf.Font("tiro").buffer)  # «Nimbus Roman», una Times
    monkeypatch.setattr(fonts, "indice_sistema", lambda *a: {"times": fonts.Familia("Nimbus Roman", {"regular": archivo})})
    traducciones = {tm._id(ts[0], c): f"Capítulo {c.numero}" for c in ts[0].celdas}
    tm.restaurar(tmp_path / "p.pdf", {0: ts}, traducciones, tmp_path / "i.pdf", tmp_path / "fuentes")
    with pymupdf.open(tmp_path / "p.pdf") as d:
        letras = {s["font"] for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]}
    assert letras and all("Nimbus" in f or "Times" in f for f in letras)


def test_rescate_no_toca_tablas_ni_mapas():
    """El rescate de párrafos sin traducir no reescribe lo que ya compuso PyLore (tablas e índices) ni
    los mapas y portadas (con una traducción que conserva nombres, tapaba las entradas del índice)."""
    from pylore.engine.pipeline import zonas_sin_rescate

    tabla = tm.Tabla(pagina=4, caja=(120, 260, 490, 580))
    zonas = zonas_sin_rescate({2: [[0, 0, 100, 100]]}, [tabla])
    assert zonas == {2: [[0, 0, 100, 100]], 4: [[120, 260, 490, 580]]}


def test_lista_de_lineas_cortas_se_traduce_por_elementos(tmp_path):
    """Pág. 4 de Lankhmar: un párrafo y debajo una lista de títulos (otro interlineado). El párrafo no
    entra en la lista; cada título es un elemento y una línea que sigue a la anterior se une a ella."""
    ruta = tmp_path / "lista.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=320, height=400)
    for i, ln in enumerate(["The following list covers every piece of Fafhrd and Gray",
                            "Mouser fiction Leiber penned during his lifetime, plus two",
                            "others not written by Fritz, in no particular order at all."]):
        p.insert_text((36, 40 + i * 12), ln, fontname="tiro", fontsize=10)
    titulos = ["The Bleak Shore (1940)", "The Howling Tower (1941)", "The Sunken Land (1942),", "and its sequel (1943)",
               "Induction (1957)"]
    for i, t in enumerate(titulos):
        p.insert_text((36, 90 + i * 18.5), t, fontname="tiro", fontsize=10)
    doc.save(ruta)
    ts = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert len(ts) == 1
    assert [c.original for c in ts[0].celdas] == ["The Bleak Shore (1940)", "The Howling Tower (1941)",
                                                  "The Sunken Land (1942), and its sequel (1943)", "Induction (1957)"]
    with pymupdf.open(tmp_path / "p.pdf") as d:
        assert "following list" in d[0].get_text()  # el párrafo lo traduce BabelDOC


def test_numeros_en_circulo_son_una_leyenda_no_una_tabla(tmp_path):
    """Ruins Death Binder, pág. 5: «① Rasgo de nivel / descripción». El número va dentro de un círculo
    dibujado: es una llamada de una leyenda, no una tabla de tirada (antes se tomaba por una, con la letra
    encogida y el título pegado al texto). Cada elemento va como lista: el título en su línea y la
    descripción debajo (BabelDOC los juntaba: «Rasgo de nivelEl valor…»)."""
    ruta = tmp_path / "leyenda.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    for i, (titulo, texto) in enumerate([("Character Level Trait", "The value under it specifies the level."),
                                         ("Spell Traits", "The values under both columns specify the tier."),
                                         ("Max Attacks Trait", "The tier specifies the maximum number of cards.")]):
        y = 60 + i * 26
        p.draw_circle((36, y - 3.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
        p.insert_text((33.5, y), str(i + 1), fontname="tiro", fontsize=8, color=(1, 1, 1))
        p.insert_text((48, y), titulo, fontname="tibo", fontsize=9)
        p.insert_text((48, y + 11), texto, fontname="tiro", fontsize=9)
    doc.save(ruta)
    tablas = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert len(tablas) == 3 and all(t.tipo == "lista" for t in tablas)
    titulo, descripcion = tablas[0].celdas
    assert "<b>" in titulo.original and "Character Level Trait" in titulo.original
    assert "The value under it" in descripcion.original and "<b>" not in descripcion.original


def test_parrafo_de_lineas_cortas_no_es_una_lista(tmp_path):
    """Ruins, pág. 22: párrafos sin justificar en una columna estrecha. Sus líneas siguen la frase (muchas
    empiezan en minúscula): no se trocean como elementos de una lista."""
    ruta = tmp_path / "parrafo.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    # Más arriba, en la misma columna, una línea más ancha (una tabla de la misma página en el original).
    p.insert_text((40, 30), "A much wider line of text further up in this very same column of the page", fontname="tiro", fontsize=11)
    lineas = ["Because of Varmas' Important", "Target ability, we need to", "the first damage to him in", "to reach and deal damage",
              "Colmund, so we use our", "card on him."]
    for i, ln in enumerate(lineas):
        p.insert_text((40, 80 + i * 13), ln, fontname="tiro", fontsize=11)
    doc.save(ruta)
    assert tm.preparar(ruta, tmp_path / "p.pdf", [1]) == []


def test_titulo_y_descripcion_partida_en_lineas_son_dos_elementos():
    """En una lista, un título en negrita va aparte y la descripción que llega al borde a media frase se
    une en un solo elemento (antes cada línea en mayúscula era un elemento: «Enemy deals…» suelto)."""
    def linea(texto, x1, negrita=False, y=0):
        fuente = "MyriadPro-Bold" if negrita else "MyriadPro-Regular"
        return {"bbox": (40, y, x1, y + 10), "spans": [{"text": texto, "font": fuente, "flags": 16 if negrita else 0}]}

    lns = [linea("Enemy Damage and Type", 140, True, 0), linea("The amount and type of damage dealt", 230, y=12),
           linea("Enemy deals. Any damage dealt by this", 229, y=24), linea("Enemy is of this type.", 150, y=36),
           linea("Publisher: Heavy Punch Games", 180, y=48)]
    elementos = [[tm._texto(ln) for ln in e] for e in tm._elementos_de_lista(lns)]
    assert elementos == [["Enemy Damage and Type"],
                         ["The amount and type of damage dealt", "Enemy deals. Any damage dealt by this", "Enemy is of this type."],
                         ["Publisher: Heavy Punch Games"]]


def test_titulo_en_negrita_sin_numero_en_circulo_no_es_una_lista(tmp_path):
    """Un encabezado normal con su párrafo debajo sigue siendo texto corrido (lo compone BabelDOC)."""
    ruta = tmp_path / "titulo.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.insert_text((48, 60), "Increase Difficulty", fontname="tibo", fontsize=9)
    p.insert_text((48, 71), "If the player finds the game too easy, he can include a card.", fontname="tiro", fontsize=9)
    doc.save(ruta)
    assert tm.preparar(ruta, tmp_path / "p.pdf", [1]) == []


def test_elemento_de_leyenda_crece_hacia_abajo_sin_encoger_la_letra(tmp_path):
    """El tester veía descripciones diminutas (pág. 5): la traducción es más larga y la celda acababa en
    la última línea del original. Ahora baja hasta la siguiente línea, sin pisarla, y no encoge."""
    ruta = tmp_path / "leyenda.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    for i, (titulo, texto) in enumerate([("Remove Area", "Area where player places Removed Action cards."),
                                         ("Skills Area", "Area where player places acquired Skill cards.")]):
        y = 60 + i * 40
        p.draw_circle((36, y - 3.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
        p.insert_text((33.5, y), str(i + 1), fontname="tiro", fontsize=8, color=(1, 1, 1))
        p.insert_text((48, y), titulo, fontname="tibo", fontsize=9)
        p.insert_text((48, y + 11), texto, fontname="tiro", fontsize=9)
    doc.save(ruta)
    tablas = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert len(tablas) == 2
    largo = "Zona donde el jugador coloca las cartas de acción retiradas, boca arriba."  # dos líneas
    traducciones = {tm._id(t, c): (largo if c.elemento else "Zona de retiradas") for t in tablas for c in t.celdas}
    tm.restaurar(tmp_path / "p.pdf", {0: tablas}, traducciones)
    with pymupdf.open(tmp_path / "p.pdf") as d:
        spans = [s for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"] if "jugador" in s["text"]]
        siguiente = min(s["bbox"][1] for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", [])
                        for s in ln["spans"] if "Zona de retiradas" in s["text"] and s["bbox"][1] > 80)
    primero = [s for s in spans if s["bbox"][1] < 90]
    assert primero and min(s["size"] for s in primero) >= 8.5
    assert max(s["bbox"][3] for s in primero) <= siguiente + 0.5  # no pisa el título siguiente


def test_encabezados_entre_parrafos_no_son_una_lista():
    """Ruins, pág. 9: encabezados de 12 pt entre párrafos de 8 pt, o un trozo que empieza a media frase
    («…do the / following per level skipped:»), no son listas. Tomarlos por una dejaba el encabezado solo
    con una línea y BabelDOC lo fundía con su párrafo («…(Modo Solo)El jugador puede…»). Un título más
    grande al principio sí vale («Defense Token / Used on an Enemy…»)."""
    def linea(texto: str, tamano: float) -> dict:
        return {"bbox": (40, 0, 200, tamano), "spans": [{"text": texto, "size": tamano, "font": "Times", "flags": 0, "bbox": (40, 0, 200, tamano)}]}
    encabezados = [linea("Just draw one card.", 8), linea("Decrease Difficulty", 12), linea("The Player can start.", 8),
                   linea("Decrease Game Length", 12), linea("The game can be shortened:", 8)]
    a_media_frase = [linea("following per level skipped:", 8), linea("- Remove 18 cards", 8), linea("- Spend 16 experience", 8),
                     linea("- Remove all Enemies", 8)]
    tarjeta = [linea("Receive Audience", 9), linea("Adventure Token", 9), linea("Indicates where the Audience", 7),
               linea("to receive Relics reside on map.", 7)]
    assert not tm._forma_de_lista(encabezados)
    assert not tm._forma_de_lista(a_media_frase)
    assert tm._forma_de_lista(tarjeta)


def test_llamada_de_dos_cifras_en_la_linea_del_titulo(tmp_path):
    """Ruins, pág. 16: «⑩ Player 2 Draw Area». Con dos cifras, número y título salen en una misma línea;
    el número se aparta y el título queda en su línea, alineado con la descripción."""
    ruta = tmp_path / "leyenda.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    for i, (titulo, texto) in enumerate([("Player 2 Draw Area", "Area where Player 2 Draws Action cards from."),
                                         ("Player 2 Store Area", "Area where Player 2 Stores Action cards.")]):
        y = 60 + i * 30
        p.draw_circle((35, y - 3), 6, color=None, fill=(0.9, 0.14, 0.13))
        p.insert_text((31, y), str(10 + i), fontname="tiro", fontsize=7, color=(1, 1, 1))
        p.insert_text((43, y), titulo, fontname="tibo", fontsize=7.5)
        p.insert_text((43, y + 11), texto, fontname="tiro", fontsize=7)
    doc.save(ruta)
    pagina = pymupdf.open(ruta)[0]
    lineas = [ln for b in pagina.get_text("dict")["blocks"] for ln in b.get("lines", [])]
    assert any(tm._texto(ln).startswith("10 Player") for ln in lineas)  # MuPDF las junta, como en el manual
    tablas = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert [c.original for c in tablas[0].celdas][0] == "<b>Player 2 Draw Area</b>"
    from pylore.engine import figures
    zonas = figures.numeros_en_insignias(pagina)
    assert len(zonas) == 2 and all(z.x1 <= 43 for z in zonas)  # el número, sin tocar el título


def test_la_descripcion_de_una_leyenda_es_un_solo_elemento(tmp_path):
    """Ruins, pág. 5: «① Health Track / …increase current health by the amount / 10, add 2 to current health
    immediately)». Una frase nueva o una línea que empieza por cifra no abren otro elemento: partida, la
    parte de en medio no podía crecer y la letra encogía."""
    ruta = tmp_path / "leyenda.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.draw_circle((36, 56.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
    p.insert_text((33.5, 60), "1", fontname="tiro", fontsize=8, color=(1, 1, 1))
    p.insert_text((48, 60), "Health Track", fontname="tibo", fontsize=9)
    for i, texto in enumerate(["Displays player's current health. When you upgrade", "the Max Health trait, increase it by the amount",
                               "10, add 2 to current health immediately.", "Some Action cards use this value."]):
        p.insert_text((48, 71 + i * 11), texto, fontname="tiro", fontsize=9)
    doc.save(ruta)
    tablas = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert len(tablas) == 1 and len(tablas[0].celdas) == 2
    assert "10, add 2" in tablas[0].celdas[1].original and "Some Action" in tablas[0].celdas[1].original


def test_leyenda_con_mas_aire_entre_titulo_y_descripcion(tmp_path):
    """Ruins, pág. 5 («⑨ Defense Track»): el salto del título a la descripción es mayor que el de las líneas
    de la descripción. No corta el elemento (antes la descripción se quedaba en su primera línea, diminuta,
    y el resto iba aparte)."""
    ruta = tmp_path / "leyenda.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    for i, titulo in enumerate(["Defense Track", "Health Track"]):
        y = 60 + i * 70
        p.draw_circle((36, y - 3.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
        p.insert_text((33.5, y), str(9 + i), fontname="tiro", fontsize=8, color=(1, 1, 1))
        p.insert_text((48, y), titulo, fontname="tibo", fontsize=9)
        for j, texto in enumerate(["Displays character's current defense. When it", "reaches zero, the player becomes undefended",
                                   "and may be affected by certain abilities."]):
            p.insert_text((48, y + 15 + j * 10), texto, fontname="tiro", fontsize=8)
    doc.save(ruta)
    tablas = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert [len(t.celdas) for t in tablas] == [2, 2]
    assert "abilities" in tablas[0].celdas[1].original


def test_un_icono_dentro_de_la_linea_no_estrecha_el_elemento(tmp_path):
    """Ruins, pág. 5 («⑫ … certain points (✋) on the track»): el icono va dentro de la línea, no es una
    ilustración a la derecha; tomarlo por una dejaba la descripción en una columna estrecha y diminuta."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.set_rect(pix.irect, (200, 180, 140))

    def pagina(ruta, icono: pymupdf.Rect) -> list:
        doc = pymupdf.open()
        p = doc.new_page(width=400, height=400)
        p.draw_circle((36, 56.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
        p.insert_text((33.5, 60), "1", fontname="tiro", fontsize=8, color=(1, 1, 1))
        p.insert_text((48, 60), "Experience Track", fontname="tibo", fontsize=9)
        p.insert_text((48, 71), "Tracks player experience as it is gained and spent. When", fontname="tiro", fontsize=8)
        p.insert_text((48, 81), "the player reaches certain points (      ) on the experience", fontname="tiro", fontsize=8)
        p.insert_text((48, 91), "track, draw a Skill card.", fontname="tiro", fontsize=8)
        p.insert_image(icono, pixmap=pix)
        doc.save(ruta)
        return tm.preparar(ruta, ruta.with_suffix(".p.pdf"), [1])

    dentro = pagina(tmp_path / "dentro.pdf", pymupdf.Rect(170, 74, 178, 82))
    assert dentro[0].celdas[1].caja[2] > 200  # el ancho de la columna (hasta 229), no hasta el icono (167)
    ilustracion = pagina(tmp_path / "derecha.pdf", pymupdf.Rect(290, 50, 380, 100))
    assert ilustracion[0].celdas[1].caja[2] <= 288  # hasta la ilustración, sin invadirla


def test_un_fondo_detras_de_la_lista_no_estrecha_el_titulo(tmp_path):
    """Ruins, pág. 5 (leyendas ①-④): la textura roja de la doble página empieza a la derecha de los
    títulos cortos («Max Attacks Trait») pero queda detrás de sus descripciones. Tomarla por una
    ilustración dejaba el título en el ancho del inglés: la traducción no cabía en una línea y toda la
    leyenda se encogía a 5 pt."""
    fondo = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    fondo.set_rect(fondo.irect, (120, 30, 30))
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.insert_image(pymupdf.Rect(150, 0, 400, 300), pixmap=fondo)
    p.draw_circle((36, 56.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
    p.insert_text((33.5, 60), "3", fontname="tiro", fontsize=8, color=(1, 1, 1))
    p.insert_text((48, 60), "Max Attacks Trait", fontname="tibo", fontsize=9)
    p.insert_text((48, 71), "The tier specifies the maximum number of Action cards", fontname="tiro", fontsize=8)
    p.insert_text((48, 81), "you can play in a Combat turn.", fontname="tiro", fontsize=8)
    ruta = tmp_path / "fondo.pdf"
    doc.save(ruta)
    titulo = tm.preparar(ruta, ruta.with_suffix(".p.pdf"), [1])[0].celdas[0]
    assert "Max Attacks Trait" in titulo.original
    assert titulo.caja[2] > 200  # el ancho de la columna (hasta 229), no hasta el fondo (147)


def _leyenda_con_icono(ruta, en_parrafo: bool = False) -> pymupdf.Rect:
    """Ruins, pág. 5: «⑫ Experience Track / … certain points (✋) on the experience track…». El icono es
    una imagen sobre un hueco de espacios de la descripción. Con `en_parrafo`, el mismo icono (la misma
    imagen) aparece también en un párrafo normal de la página (pág. 6). Devuelve la caja del icono."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.set_rect(pix.irect, (200, 180, 140))
    doc = pymupdf.open()
    p = doc.new_page(width=400, height=400)
    p.draw_circle((36, 56.5), 5.5, color=None, fill=(0.9, 0.14, 0.13))
    p.insert_text((33.5, 60), "1", fontname="tiro", fontsize=8, color=(1, 1, 1))
    p.insert_text((48, 60), "Experience Track", fontname="tibo", fontsize=9)
    p.insert_text((48, 71), "Tracks player experience as it is gained and spent. When", fontname="tiro", fontsize=8)
    antes, hueco = "the player reaches certain points (", "        "
    p.insert_text((48, 81), antes + hueco + ") on the experience", fontname="tiro", fontsize=8)
    p.insert_text((48, 91), "track, draw a Skill card.", fontname="tiro", fontsize=8)
    x = 48 + pymupdf.get_text_length(antes, "tiro", 8)
    icono = pymupdf.Rect(x + 2, 74, x + pymupdf.get_text_length(hueco, "tiro", 8) - 2, 82)
    xref = p.insert_image(icono, pixmap=pix)
    if en_parrafo:
        p.insert_text((48, 300), "Example: it is a success (" + hueco + ") so the Enemy loses one point.", fontname="tiro", fontsize=8)
        x2 = 48 + pymupdf.get_text_length("Example: it is a success (", "tiro", 8)
        p.insert_image(pymupdf.Rect(x2 + 2, 293, x2 + pymupdf.get_text_length(hueco, "tiro", 8) - 2, 301), xref=xref)
    doc.save(ruta)
    return icono


def _imagenes(ruta) -> list[pymupdf.Rect]:
    with pymupdf.open(ruta) as d:
        return [pymupdf.Rect(i["bbox"]) for i in d[0].get_image_info()]


def test_icono_dentro_de_un_elemento_de_lista_viaja_con_su_frase(tmp_path):
    """Ruins, págs. 5 a 7: el icono de una frase dentro de una lista se quedaba en su sitio y tapaba la
    traducción. Ahora va en la celda como una marca ⟦1⟧ y se dibuja donde quede en la traducción."""
    original, copia, carpeta = tmp_path / "o.pdf", tmp_path / "t.pdf", tmp_path / "icons"
    icono = _leyenda_con_icono(original)
    tablas = tm.preparar(original, copia, [1], carpeta_iconos=carpeta)
    descripcion = tablas[0].celdas[1]
    assert "points ( ⟦1⟧ ) on the" in descripcion.original and len(descripcion.iconos) == 1
    assert (carpeta / descripcion.iconos[0].archivo).exists()
    assert not any(abs(r.x0 - icono.x0) < 1 and abs(r.y0 - icono.y0) < 1 for r in _imagenes(copia))  # fuera de la copia

    trad = {tm._id(tablas[0], c): t for c, t in zip(tablas[0].celdas, [
        "<b>Marcador de experiencia</b>",
        "Registra la experiencia del jugador. Al alcanzar ciertos puntos del marcador (⟦1⟧), roba una carta de habilidad."],
        strict=True)}
    assert tm.restaurar(copia, {0: tablas}, trad, carpeta_iconos=carpeta) == 1
    with pymupdf.open(copia) as d:
        marcador = next(w for w in d[0].get_text("words") if w[4].startswith("marcador") and w[1] > 62)
    nuevos = [r for r in _imagenes(copia) if r.width < 30]
    assert len(nuevos) == 1  # una sola vez, junto a «marcador (», y no en su sitio viejo
    assert nuevos[0].x0 > marcador[2] - 1 and abs(nuevos[0].y0 - marcador[1]) < 6
    assert not (abs(nuevos[0].x0 - icono.x0) < 1 and abs(nuevos[0].y0 - icono.y0) < 1)


def test_icono_compartido_con_un_parrafo_se_compone_en_los_dos(tmp_path):
    """Ruins, pág. 6: la misma imagen está en una lista y en un párrafo normal. Al quitarla de la copia por
    su nombre se van las dos; el párrafo la compone `iconos` aunque ya no esté en la copia."""
    from pylore.engine import iconos
    from pylore.engine.pipeline import zonas_sin_rescate

    original, copia = tmp_path / "o.pdf", tmp_path / "t.pdf"
    _leyenda_con_icono(original, en_parrafo=True)
    tablas = tm.preparar(original, copia, [1], carpeta_iconos=tmp_path / "icons")
    assert sum(len(c.iconos) for t in tablas for c in t.celdas) == 1
    assert not [r for r in _imagenes(copia) if r.width < 30]  # las dos apariciones, fuera de la copia
    parrafos = iconos.preparar(copia, original, tmp_path / "i.pdf", [1], tmp_path / "icons",
                               zonas_sin_rescate({}, tablas))
    assert len(parrafos) == 1 and "success ( ⟦1⟧ )" in parrafos[0].original


def test_lista_con_su_titulo_encima_se_reconoce_sin_el_titulo(tmp_path):
    """Pág. 2 de Ruins: «70 Tokens (see page 21…):» y debajo, con otro interlineado, «3 x Stun / 6 x Target
    / …». El título rompía la lista y BabelDOC lo juntaba todo en un párrafo. La lista se reconoce y el
    título se queda para BabelDOC."""
    ruta = tmp_path / "fichas.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=300)
    p.insert_text((60, 60), "70 Tokens (see page 21 for which is which):", fontname="helv", fontsize=8)
    for i, t in enumerate(["3 x Stun", "6 x Target (for Co-op)", "6 x Vulnerability", "15 x Wound"]):
        p.insert_text((60, 76 + i * 10.7), t, fontname="helv", fontsize=8)
    doc.save(ruta)
    ts = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert [c.original for t in ts for c in t.celdas] == ["3 x Stun", "6 x Target (for Co-op)", "6 x Vulnerability", "15 x Wound"]
    with pymupdf.open(tmp_path / "p.pdf") as d:
        assert "70 Tokens" in d[0].get_text()


def _pies_de_ilustracion(ruta):
    """Págs. 2 y 27 de Ruins: dos ilustraciones (una imagen y un dibujo, como un QR) con su pie centrado
    debajo, los dos pies en la misma línea. Devuelve el centro de cada pie."""
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=300)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.set_rect(pix.irect, (90, 90, 90))
    p.insert_image(pymupdf.Rect(30, 40, 170, 150), pixmap=pix)
    p.draw_rect(pymupdf.Rect(220, 40, 360, 150), color=(0, 0, 0), fill=(0, 0, 0))
    centros = []
    for x0, x1, texto in ((30, 170, "1 Map Board (double sided)"), (220, 360, "3 Player Boards (1 Solo and 2 Co-op)")):
        ancho = pymupdf.get_text_length(texto, "helv", 8)
        p.insert_text(((x0 + x1 - ancho) / 2, 165), texto, fontname="helv", fontsize=8)
        centros.append((x0 + x1) / 2)
    p.insert_textbox(pymupdf.Rect(30, 200, 390, 280), "Some running text in the body of the page, long enough to be the "
                     "body size of the page and to set the median size of its letters. " * 2, fontname="helv", fontsize=8)
    doc.save(ruta)
    return centros


def test_pies_de_ilustracion_en_la_misma_linea_se_traducen_por_separado(tmp_path):
    """BabelDOC juntaba «1 Map Board (double sided)» y «3 Player Boards…» en un párrafo que cruzaba las
    dos ilustraciones. Cada pie se traduce aparte y se escribe centrado bajo la suya."""
    ruta = tmp_path / "pies.pdf"
    centros = _pies_de_ilustracion(ruta)
    destino = tmp_path / "p.pdf"
    ts = tm.preparar(ruta, destino, [1])
    pies = [c for t in ts for c in t.celdas]
    assert [c.original for c in pies] == ["1 Map Board (double sided)", "3 Player Boards (1 Solo and 2 Co-op)"]
    with pymupdf.open(destino) as d:
        assert "Map Board" not in d[0].get_text() and "running text" in d[0].get_text()
    traducciones = {f"{ts[0].clave}-f0-c0": "1 tablero de mapa (de doble cara)",
                    f"{ts[0].clave}-f0-c1": "3 tableros de jugador (1 en solitario y 2 cooperativos)"}
    assert tm.restaurar(destino, {0: ts}, traducciones) == 1
    with pymupdf.open(destino) as d:
        lineas = [ln for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", [])
                  if "tablero" in "".join(s["text"] for s in ln["spans"])]
    assert len(lineas) == 2
    for ln, centro in zip(sorted(lineas, key=lambda ln: ln["bbox"][0]), centros, strict=True):
        assert abs((ln["bbox"][0] + ln["bbox"][2]) / 2 - centro) < 3  # centrado bajo su ilustración
    assert sorted(lineas, key=lambda ln: ln["bbox"][0])[0]["bbox"][2] < 220  # sin invadir la de al lado


def test_el_pie_no_se_sale_del_recuadro_que_lo_contiene(tmp_path):
    """Pág. 27 de Ruins: los pies de los QR están dentro de un recuadro blanco que acaba justo debajo. La
    traducción, más larga, bajaba a una segunda línea fuera del recuadro: se queda dentro, más pequeña."""
    ruta = tmp_path / "qr.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=420, height=300)
    p.draw_rect(pymupdf.Rect(10, 30, 410, 182), color=None, fill=(1, 1, 1))  # el recuadro blanco
    for x0, texto in ((20, "Watch How to Play Video"), (150, "Play the Online Scenario"), (280, "Read Player Guide")):
        p.draw_rect(pymupdf.Rect(x0, 40, x0 + 120, 160), color=(0, 0, 0), fill=(0, 0, 0))  # el QR
        ancho = pymupdf.get_text_length(texto, "hebo", 9)
        p.insert_text((x0 + 60 - ancho / 2, 175), texto, fontname="hebo", fontsize=9)
    doc.save(ruta)
    destino = tmp_path / "p.pdf"
    ts = tm.preparar(ruta, destino, [1])
    assert [c.original for t in ts for c in t.celdas] == ["<b>Watch How to Play Video</b>", "<b>Play the Online Scenario</b>",
                                                          "<b>Read Player Guide</b>"]
    assert all(c.caja[3] <= 182 for t in ts for c in t.celdas)
    largo = {f"{ts[0].clave}-f0-c{i}": t for i, t in enumerate(["Ver el vídeo de cómo se juega", "Jugar el escenario en línea",
                                                                  "Leer la guía del jugador"])}
    tm.restaurar(destino, {0: ts}, largo)
    with pymupdf.open(destino) as d:
        palabras = [w for w in d[0].get_text("words") if w[1] > 160]
    assert palabras and max(w[3] for w in palabras) <= 180


def test_indice_con_intervalos_de_paginas(tmp_path):
    """Pág. 3 de Ruins: entradas con intervalo («Setup ….. 18-19»). No se reconocían como índice y BabelDOC
    juntaba de «Solo Play» a «Boss Encounter Example» en un párrafo sin puntos guía."""
    ruta = tmp_path / "indice.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=320, height=300)
    entradas = [("Intro", "17"), ("Setup", "18-19"), ("Areas of Play", "20-21"), ("Boss Encounter Example", "41-43")]
    for i, (titulo, n) in enumerate(entradas):
        texto = titulo + "...."
        while pymupdf.get_text_length(texto + "." + f" {n}", fontname="helv", fontsize=8) < 250:
            texto += "."
        fin = 286 - pymupdf.get_text_length(f"{texto} {n}", fontname="helv", fontsize=8)
        p.insert_text((fin, 40 + i * 16), f"{texto} {n}", fontname="helv", fontsize=8)
    doc.save(ruta)
    ts = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert [(c.original, c.numero) for t in ts for c in sorted(t.celdas, key=lambda c: c.fila)] == entradas


def test_los_apartados_sin_numero_entre_entradas_son_parte_del_indice(tmp_path):
    """Pág. 3 de Ruins: «Solo Play» (sin número) agrupa las entradas de debajo. Fuera del índice, BabelDOC
    lo escribía con otra letra, diminuto y partido en dos líneas encima de la entrada siguiente."""
    ruta = tmp_path / "indice.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=320, height=300)
    filas = [("Combat", "15", 30), ("Game Modes", "16", 30), ("Solo Play", "", 30), ("Intro", "17", 44), ("Setup", "18-19", 44),
             ("Co-op Play", "", 30), ("Intro", "26-27", 44)]
    for i, (titulo, n, x) in enumerate(filas):
        if not n:
            p.insert_text((x, 40 + i * 16), titulo, fontname="hebo", fontsize=10)
            continue
        texto = titulo + "...."
        while pymupdf.get_text_length(texto + "." + f" {n}", fontname="helv", fontsize=8) < 286 - x:
            texto += "."
        fin = 286 - pymupdf.get_text_length(f"{texto} {n}", fontname="helv", fontsize=8)
        p.insert_text((fin, 40 + i * 16), f"{texto} {n}", fontname="helv", fontsize=8)
    doc.save(ruta)
    ts = tm.preparar(ruta, tmp_path / "p.pdf", [1])
    assert [(c.original, c.numero) for t in ts for c in sorted(t.celdas, key=lambda c: c.fila)] == [
        ("Combat", "15"), ("Game Modes", "16"), ("<b>Solo Play</b>", ""), ("Intro", "17"), ("Setup", "18-19"),
        ("<b>Co-op Play</b>", ""), ("Intro", "26-27")]
    with pymupdf.open(tmp_path / "p.pdf") as d:
        assert "Solo Play" not in d[0].get_text()


# ─── Cuadrícula sin filetes: varias columnas alineadas, un renglón por fila ────────────────────
def _pagina_con_cuadricula(tmp_path, filas, columnas=(45, 226, 404), paso=18):
    ruta = tmp_path / "cuadricula.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=612, height=400)
    for i, fila in enumerate(filas):
        for x, texto in zip(columnas, fila, strict=False):
            p.insert_text((x, 60 + i * paso), texto, fontname="tiro", fontsize=10)
    doc.save(ruta)
    return ruta


def test_cuadricula_sin_filetes_es_una_tabla_con_todas_sus_columnas(tmp_path):
    filas = [("Type", "Hit Die Roll Bonus", "Cost"), ("Average Wine", "+0", "5 b.a."), ("Average Brandy", "+1", "2 s.s."),
             ("Sour Wine", "+1", "1 c.p."), ("Mingol Kumis", "+1", "8 i.t."), ("Old Wine", "+2", "8 c.p.")]
    ruta = _pagina_con_cuadricula(tmp_path, filas)
    with pymupdf.open(ruta) as d:
        ts, _ = tm.tablas_de_pagina(d[0], 1)
    assert [t.tipo for t in ts] == ["tabla"]  # antes: dos «listas» con las columnas 2 y 3 y la primera sin tocar
    celdas = {(c.fila, c.columna): c.original for c in ts[0].celdas}
    assert len(celdas) == 18
    assert celdas[(0, 1)] == "Hit Die Roll Bonus" and celdas[(1, 0)] == "Average Wine" and celdas[(5, 2)] == "8 c.p."


def test_texto_en_dos_columnas_no_es_una_cuadricula(tmp_path):
    ruta = tmp_path / "prosa.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=612, height=400)
    for i in range(8):
        p.insert_text((45, 60 + i * 12), "Una línea de texto corrido que ocupa casi toda la columna", fontname="tiro", fontsize=10)
        p.insert_text((330, 60 + i * 12), "Otra línea de la segunda columna con bastante texto también", fontname="tiro", fontsize=10)
    doc.save(ruta)
    with pymupdf.open(ruta) as d:
        assert tm.detectar_cuadricula(d[0], []) == []


def test_cuadricula_de_tres_filas_no_basta(tmp_path):
    ruta = _pagina_con_cuadricula(tmp_path, [("a", "b", "c"), ("d", "e", "f"), ("g", "h", "i")])
    with pymupdf.open(ruta) as d:
        assert tm.detectar_cuadricula(d[0], []) == []
