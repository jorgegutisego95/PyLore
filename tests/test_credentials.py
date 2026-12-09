from pylore import credentials


def test_guardar_leer_y_borrar_en_el_llavero(llavero, carpeta_app):
    assert credentials.leer("openai") == (None, "")
    assert credentials.guardar("openai", "  sk-prueba-1234567890  ") == "llavero del sistema"
    assert llavero.datos[("pylore", "openai")] == "sk-prueba-1234567890"
    assert credentials.leer("openai") == ("sk-prueba-1234567890", "llavero del sistema")
    estado = credentials.estado("openai")
    assert estado.configurada and "sk-" not in repr(estado)
    credentials.borrar("openai")
    assert credentials.leer("openai") == (None, "")


def test_el_env_sirve_de_reserva(llavero, carpeta_app):
    (carpeta_app / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-desde-env-123456\n", encoding="utf-8")
    assert credentials.leer("anthropic") == ("sk-ant-desde-env-123456", "archivo .env")


def test_sin_llavero_se_usa_archivo_local(carpeta_app, monkeypatch):
    monkeypatch.setattr(credentials, "_llavero", lambda: None)
    assert credentials.guardar("gemini", "AIzaArchivoLocal123456") == "archivo local"
    assert credentials.leer("gemini") == ("AIzaArchivoLocal123456", "archivo local")
