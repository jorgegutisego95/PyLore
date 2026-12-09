import pytest

from pylore import config


def test_env_con_finales_windows(carpeta_app):
    (carpeta_app / ".env").write_bytes(
        b"# comentario\r\nGEMINI_API_KEY=abc123456789\r\nGEMINI_MODEL=gemini-4-neon\r\nGEMINI_THINKING_LEVEL=HIGH\r\n"
    )
    a = config.cargar_ajustes()
    assert a.modelo == "gemini-4-neon" and a.nivel_razonamiento == "high"
    assert config.valores_env()["GEMINI_API_KEY"] == "abc123456789"


def test_valores_por_defecto(carpeta_app):
    a = config.cargar_ajustes()
    assert (a.modelo, a.nivel_razonamiento, a.lotes_por_peticion) == ("gemini-3.5-flash-lite", "low", 8)


@pytest.mark.parametrize("nivel", ["minimal", "max", ""])
def test_niveles_no_validos(nivel):
    with pytest.raises(ValueError):
        config.Ajustes(nivel_razonamiento=nivel).validar()


def test_guardar_y_cargar_ajustes(carpeta_app):
    config.guardar_ajustes(config.Ajustes(modelo="gemini-4-neon", concurrencia=2, peticiones_por_minuto=5))
    a = config.cargar_ajustes()
    assert (a.modelo, a.concurrencia, a.peticiones_por_minuto) == ("gemini-4-neon", 2, 5)
    assert "API" not in (carpeta_app / "datos" / "ajustes.json").read_text(encoding="utf-8")


def test_ajustes_corruptos_vuelven_a_valores_por_defecto(carpeta_app):
    (carpeta_app / "datos").mkdir(exist_ok=True)
    (carpeta_app / "datos" / "ajustes.json").write_text('{"nivel_razonamiento": "minimal"}', encoding="utf-8")
    assert config.cargar_ajustes().nivel_razonamiento == "low"


@pytest.mark.parametrize("lotes", [0, 17])
def test_lotes_por_peticion_fuera_de_rango(lotes):
    with pytest.raises(ValueError):
        config.Ajustes(lotes_por_peticion=lotes).validar()


def test_cadena_con_respaldo_ligero():
    a = config.Ajustes(proveedor="gemini", modelo="gemini-4-hydrogen",
                       respaldo=[{"proveedor": "openai", "modelo": "gpt-x", "nivel": "low"}])
    assert [e["modelo"] for e in a.cadena("gemini-3.5-flash-lite")] == ["gemini-4-hydrogen", "gpt-x", "gemini-3.5-flash-lite"]
    a.respaldo_ligero = False
    assert [e["modelo"] for e in a.cadena("gemini-3.5-flash-lite")] == ["gemini-4-hydrogen", "gpt-x"]
    a.respaldo_ligero, a.modelo = True, "gemini-3.5-flash-lite"
    assert [e["modelo"] for e in a.cadena("gemini-3.5-flash-lite")] == ["gemini-3.5-flash-lite", "gpt-x"]  # sin duplicar
