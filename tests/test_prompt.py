from pylore.glosario import EntradaGlosario
from pylore.prompt import construir_prompt_sistema


def test_reglas_de_fidelidad_y_conservacion():
    p = construir_prompt_sistema("en")
    for clave in ("FIEL, LITERAL Y COMPLETA", "NUNCA resumas", "castellano de España", "{v1}", "1d20", "2d6+3", "inglés"):
        assert clave in p
    assert "cursiva" in p and "tablas" in p


def test_auto_y_glosario():
    p = construir_prompt_sistema("auto", [EntradaGlosario("saving throw", "tirada de salvación")])
    assert "detección automática" in p
    assert "saving throw → tirada de salvación" in p


def test_sin_glosario_no_hay_bloque():
    assert "GLOSARIO" not in construir_prompt_sistema("en")
