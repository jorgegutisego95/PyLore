from pathlib import Path

from pylore.glosario import cargar_glosario, rutas_glosario_para


def test_formato_basico_comentarios_y_cabecera(tmp_path: Path):
    g = tmp_path / "glosario.csv"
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
    assert candidatos == [carpeta_app / "glosario.csv", pdf.parent / "glosario.csv"]
    personalizado = tmp_path / "mio.csv"
    assert rutas_glosario_para(pdf, personalizado) == [personalizado]


def test_conversion_a_babeldoc():
    from pylore.glosario import EntradaGlosario, a_glosario_babeldoc

    assert a_glosario_babeldoc([]) is None
    g = a_glosario_babeldoc([EntradaGlosario("hit points", "puntos de golpe")])
    assert g.get_active_entries_for_text("You lose 5 hit points.") == [("hit points", "puntos de golpe")]


def test_guardar_y_releer_glosario(tmp_path):
    from pylore.glosario import EntradaGlosario, guardar_glosario

    ruta = guardar_glosario(tmp_path / "g.csv", [EntradaGlosario("hit points", "puntos de golpe"), EntradaGlosario("Init", "Iniciativa")])
    assert [(e.original, e.traduccion) for e in cargar_glosario([ruta])] == [("hit points", "puntos de golpe"), ("Init", "Iniciativa")]


def test_glosario_por_idioma_de_destino(tmp_path):
    from pylore.glosario import a_glosario_babeldoc, cargar_glosario

    g = tmp_path / "glosario.csv"
    g.write_text("hit points;puntos de golpe\nhit points;pontos de vida;pt-BR\nhit points;points de vie;fr\n", encoding="utf-8")
    entradas = cargar_glosario([g])
    assert len(entradas) == 3  # el mismo término puede tener una traducción por idioma
    texto = "You lose 5 hit points."
    assert a_glosario_babeldoc(entradas, "es").get_active_entries_for_text(texto) == [("hit points", "puntos de golpe")]
    assert a_glosario_babeldoc(entradas, "pt-PT").get_active_entries_for_text(texto) == [("hit points", "pontos de vida")]
    assert a_glosario_babeldoc(entradas, "ja") is None
