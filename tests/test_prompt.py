import pytest

from pylore.glossary import EntradaGlosario
from pylore.prompt import construir_prompt_sistema, prompt_parrafo


def test_reglas_de_fidelidad_y_conservacion():
    p = construir_prompt_sistema("en", "es")
    for clave in ("FAITHFULLY, LITERALLY AND COMPLETELY", "NEVER summarize", "Spanish from Spain", "vosotros",
                  "{v1}", "1d20", "2d6+3", "Source language: English"):
        assert clave in p
    assert "italics" in p and "tables" in p and "stat blocks" in p and "hyphen" in p


@pytest.mark.parametrize("destino", ["es", "es-419"])
def test_siglas_en_espanol(destino):
    """Siglas de las ediciones en español, iguales en todo el documento (antes alternaban DC y CD)."""
    p = construir_prompt_sistema("en", destino)
    for par in ("AC → CA", "DC → CD", "HD → DG", "hp → pg", "Will → Vol", "gp → po", "sp → pp", "pp → ppt"):
        assert par in p
    assert "'Ini +1; Atq mordisco +3 cuerpo a cuerpo (1d6); CA 12" in p and "same way everywhere" in p


def test_siglas_en_otros_idiomas():
    p = construir_prompt_sistema("en", "de")
    assert "AC → CA" not in p and "well-established ones; otherwise keep the source abbreviations" in p


@pytest.mark.parametrize(("destino", "nombre"), [("pt-BR", "Brazilian Portuguese"), ("zh-CN", "Simplified Chinese"),
                                                 ("en", "English"), ("ko-kr", "Korean")])
def test_cualquier_idioma_de_destino(destino, nombre):
    p = construir_prompt_sistema("fr", destino)
    assert f"Translate into {nombre}" in p and "Source language: French" in p
    assert "vosotros" not in p
    assert nombre in prompt_parrafo(destino, "Hello {v1}")


def test_destino_desconocido():
    with pytest.raises(ValueError):
        construir_prompt_sistema("en", "xx")


def test_auto_y_glosario():
    p = construir_prompt_sistema("auto", "es", [EntradaGlosario("saving throw", "tirada de salvación")])
    assert "detect it automatically" in p
    assert "saving throw → tirada de salvación" in p


def test_sin_glosario_no_hay_bloque():
    assert "GLOSSARY" not in construir_prompt_sistema("en")


def test_peticion_de_revision_con_lo_seleccionado():
    """Retraducir lo seleccionado: el fragmento marcado y las indicaciones del usuario van en las reglas."""
    from pylore.prompt import construir_prompt_sistema

    sin = construir_prompt_sistema("en", "es")
    assert "REVIEW REQUEST" not in sin
    con = construir_prompt_sistema("en", "es", fragmento="Tirada de salvacion", indicaciones="Usa «tirada de salvación».")
    assert "REVIEW REQUEST" in con and "«Tirada de salvacion»" in con and "Usa «tirada de salvación»." in con
