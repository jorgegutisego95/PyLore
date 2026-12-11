from pathlib import Path

from pylore.glossary import cargar_glosario, rutas_glosario_para


def test_formato_basico_comentarios_y_cabecera(tmp_path: Path):
    g = tmp_path / "glossary.csv"
    g.write_text(
        "﻿término_original;traducción\n# comentario\n\nhit points;puntos de golpe\n"
        "saving throw ; tirada de salvación \nsolo_una_columna\nvacío;\n",
        encoding="utf-8",
    )
    entradas = cargar_glosario([g])
    assert [(e.original, e.traduccion) for e in entradas] == [
        ("hit points", "puntos de golpe"),
        ("saving throw", "tirada de salvación"),
    ]


def test_el_glosario_posterior_tiene_prioridad(tmp_path: Path):
    a = tmp_path / "a.csv"
    b = tmp_path / "b.csv"
    a.write_text("Armor Class;clase de armadura\nInitiative;iniciativa\n", encoding="utf-8")
    b.write_text("armor class;CA\n", encoding="utf-8")
    entradas = {e.original.lower(): e.traduccion for e in cargar_glosario([a, b])}
    assert entradas == {"armor class": "CA", "initiative": "iniciativa"}


def test_ruta_inexistente_se_ignora(tmp_path: Path):
    assert cargar_glosario([tmp_path / "no_existe.csv"]) == []


def test_rutas_glosario_por_defecto(carpeta_app: Path, tmp_path: Path):
    pdf = tmp_path / "otra" / "manual.pdf"
    candidatos = rutas_glosario_para(pdf)
    assert candidatos == [carpeta_app / "glossary.csv", pdf.parent / "glossary.csv"]
    personalizado = tmp_path / "mio.csv"
    assert rutas_glosario_para(pdf, personalizado) == [personalizado]
    # Un glosario con el nombre de las versiones anteriores junto al PDF se sigue usando.
    pdf.parent.mkdir(parents=True)
    (pdf.parent / "glosario.csv").write_text("Mouser;Ratón\n", encoding="utf-8")
    assert rutas_glosario_para(pdf)[-1] == pdf.parent / "glosario.csv"


def test_conversion_a_babeldoc():
    from pylore.glossary import EntradaGlosario, a_glosario_babeldoc

    assert a_glosario_babeldoc([]) is None
    g = a_glosario_babeldoc([EntradaGlosario("hit points", "puntos de golpe")])
    assert g.get_active_entries_for_text("You lose 5 hit points.") == [("hit points", "puntos de golpe")]


def test_guardar_y_releer_glosario(tmp_path):
    from pylore.glossary import EntradaGlosario, guardar_glosario

    ruta = guardar_glosario(tmp_path / "g.csv", [EntradaGlosario("hit points", "puntos de golpe"), EntradaGlosario("Init", "Iniciativa")])
    assert [(e.original, e.traduccion) for e in cargar_glosario([ruta])] == [("hit points", "puntos de golpe"), ("Init", "Iniciativa")]


def test_glosario_por_idioma_de_destino(tmp_path):
    from pylore.glossary import a_glosario_babeldoc, cargar_glosario

    g = tmp_path / "glossary.csv"
    g.write_text("hit points;puntos de golpe\nhit points;pontos de vida;pt-BR\nhit points;points de vie;fr\n", encoding="utf-8")
    entradas = cargar_glosario([g])
    assert len(entradas) == 3  # el mismo término puede tener una traducción por idioma
    texto = "You lose 5 hit points."
    assert a_glosario_babeldoc(entradas, "es").get_active_entries_for_text(texto) == [("hit points", "puntos de golpe")]
    assert a_glosario_babeldoc(entradas, "pt-PT").get_active_entries_for_text(texto) == [("hit points", "pontos de vida")]
    assert a_glosario_babeldoc(entradas, "ja") is None


def test_sugerir_terminos_descarta_fichas_creditos_y_marcas_de_tienda(fabrica_pdf):
    from pylore.glossary import sugerir_terminos

    pagina = (
        "The priests of Mordiggian wait in Lankhmar. Pilgrims of Mordiggian come to Lankhmar by night, "
        "and the cult of Mordiggian grows. Will McAusland drew the maps; ask Will McAusland. Many thanks to Will McAusland.\n"
        "Death Cultist (4): Init +1; Atk claw +0 melee; AC 12; Act 1d20; SV Fort +1, Ref +1, Will +0.\n"
        "Writer: Ana Gil. Editor: Ana Gil. This product is Open Game Content under the Open Game License. "
        "Wizards of the Coast, Inc. Copyright Goodman Games.\n"
        "Lucia Perez (Order #53616427)\n"
    )
    nombres = {t["original"] for t in sugerir_terminos(fabrica_pdf("ficha.pdf", [pagina] * 4))}
    assert {"Mordiggian", "Lankhmar", "Will McAusland"} <= nombres
    assert not nombres & {"Atk", "Act", "Fort", "Ref", "Init", "Open Game Content", "Open Game License", "Inc", "Writer", "Editor"}
    assert not any("Lucia" in n or "Perez" in n for n in nombres)  # el comprador del PDF no es un término


def test_terminologia_extraida_por_babeldoc(tmp_path):
    from pylore.engine.pipeline import leer_terminos_extraidos

    a = tmp_path / "chunk0000-glossary.csv"
    a.write_text("﻿source,target,tgt_lng\nLankhmar,Lankhmar,es\nGray Mouser,Ratonero Gris,es\nFate,,es\n"
                 "\"Thieves, Guild\",\"Gremio, de Ladrones\",es\n", encoding="utf-8")
    b = tmp_path / "chunk0001-glossary.csv"
    b.write_text("source,target,tgt_lng\ngray mouser,Ratón Gris,es\nNingauble,Ningauble,\n" + "x" * 90 + ",y,es\n", encoding="utf-8")
    roto = tmp_path / "roto.csv"
    roto.write_bytes(b"\xff\xfe\x00basura")
    terminos = leer_terminos_extraidos([a, b, roto, tmp_path / "no-existe.csv"], {"lankhmar"})
    assert terminos == [{"original": "Gray Mouser", "traduccion": "Ratonero Gris"},
                        {"original": "Thieves, Guild", "traduccion": "Gremio, de Ladrones"},
                        {"original": "Ningauble", "traduccion": "Ningauble"}]
