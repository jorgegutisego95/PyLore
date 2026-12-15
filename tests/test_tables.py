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
    dibujado: es una llamada de una leyenda y se deja como párrafos (antes se tomaba por tabla de tirada,
    con la letra encogida y el título pegado al texto)."""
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
    assert tm.preparar(ruta, tmp_path / "p.pdf", [1]) == []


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
