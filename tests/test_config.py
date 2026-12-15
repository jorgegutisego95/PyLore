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
    assert (a.modelo, a.nivel_razonamiento, a.lotes_por_peticion) == ("gemini-3.8-flash", "low", 12)
    # Cadena por defecto: el mejor Flash gratuito, otro Flash gratuito de respaldo y Flash-Lite al final.
    assert [e["modelo"] for e in a.cadena("gemini-3.5-flash-lite")] == ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]


@pytest.mark.parametrize("nivel", ["minimal", "max", ""])
def test_niveles_no_validos(nivel):
    with pytest.raises(ValueError):
        config.Ajustes(nivel_razonamiento=nivel).validar()


def test_guardar_y_cargar_ajustes(carpeta_app):
    config.guardar_ajustes(config.Ajustes(modelo="gemini-4-neon", concurrencia=2, peticiones_por_minuto=5))
    a = config.cargar_ajustes()
    assert (a.modelo, a.concurrencia, a.peticiones_por_minuto) == ("gemini-4-neon", 2, 5)
    assert "API" not in (carpeta_app / "data" / "settings.json").read_text(encoding="utf-8")


def test_ajustes_corruptos_vuelven_a_valores_por_defecto(carpeta_app):
    (carpeta_app / "data").mkdir(exist_ok=True)
    (carpeta_app / "data" / "settings.json").write_text('{"nivel_razonamiento": "minimal"}', encoding="utf-8")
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


def test_ajustes_antiguos_pasan_a_12_lotes(tmp_path):
    import json

    from pylore import config

    (tmp_path / "data").mkdir()
    archivo = tmp_path / "data" / "settings.json"
    archivo.write_text(json.dumps({"lotes_por_peticion": 8, "modelo": "gemini-3.5-flash"}), encoding="utf-8")
    a = config.cargar_ajustes(tmp_path)
    assert a.lotes_por_peticion == 12 and a.version == 3 and a.modelo == "gemini-3.8-flash"
    archivo.write_text(json.dumps({"lotes_por_peticion": 5}), encoding="utf-8")  # elegido a mano: se respeta
    assert config.cargar_ajustes(tmp_path).lotes_por_peticion == 5
    archivo.write_text(json.dumps({"lotes_por_peticion": 8, "version": 2}), encoding="utf-8")  # ya en versión 2
    assert config.cargar_ajustes(tmp_path).lotes_por_peticion == 8


def test_migracion_al_mejor_flash_gratuito(tmp_path):
    """Ajustes de la versión 2 (Flash-Lite o 3.5 Flash por defecto, que al agotarse pasaba a «flash» y
    no a «lite»): pasan a 3.8 Flash con 3.6 Flash de respaldo. Lo elegido a mano se respeta."""
    import json

    from pylore import config

    (tmp_path / "data").mkdir()
    archivo = tmp_path / "data" / "settings.json"
    archivo.write_text(json.dumps({"version": 2, "modelo": "gemini-3.5-flash",
                                   "respaldo": [{"proveedor": "gemini", "modelo": "gemini-3.5-flash", "nivel": "low"}]}), encoding="utf-8")
    a = config.cargar_ajustes(tmp_path)
    assert a.modelo == "gemini-3.8-flash" and [e["modelo"] for e in a.respaldo] == ["gemini-3.6-flash"]
    archivo.write_text(json.dumps({"version": 2, "modelo": "gemini-4-hydrogen",
                                   "respaldo": [{"proveedor": "openai", "modelo": "gpt-x", "nivel": "low"}]}), encoding="utf-8")
    a = config.cargar_ajustes(tmp_path)
    assert a.modelo == "gemini-4-hydrogen" and [e["modelo"] for e in a.respaldo] == ["gpt-x"]


def test_fuentes_elegidas_mal_formadas_se_descartan():
    from pylore import config

    assert config.fuentes_validas({"marcellus": "sistema:p052", "myriad": "archivo:Mia Fuente.otf",
                                   "x": "archivo:../../etc/passwd", "Mal": "sistema:p052", "y": 3}) == {
        "marcellus": "sistema:p052", "myriad": "archivo:Mia Fuente.otf"}
    assert config.fuentes_validas(None) == {}
