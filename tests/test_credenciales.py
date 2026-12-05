from pylore import credenciales


def test_guardar_leer_y_borrar_en_el_llavero(llavero, carpeta_app):
    assert credenciales.leer("openai") == (None, "")
    assert credenciales.guardar("openai", "  sk-prueba-1234567890  ") == "llavero del sistema"
    assert llavero.datos[("pylore", "openai")] == "sk-prueba-1234567890"
    assert credenciales.leer("openai") == ("sk-prueba-1234567890", "llavero del sistema")
    estado = credenciales.estado("openai")
    assert estado.configurada and "sk-" not in repr(estado)
    credenciales.borrar("openai")
    assert credenciales.leer("openai") == (None, "")


def test_el_env_sirve_de_reserva(llavero, carpeta_app):
    (carpeta_app / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-desde-env-123456\n", encoding="utf-8")
    assert credenciales.leer("anthropic") == ("sk-ant-desde-env-123456", "archivo .env")


def test_sin_llavero_se_usa_archivo_local(carpeta_app, monkeypatch):
    monkeypatch.setattr(credenciales, "_llavero", lambda: None)
    assert credenciales.guardar("gemini", "AIzaArchivoLocal123456") == "archivo local"
    assert credenciales.leer("gemini") == ("AIzaArchivoLocal123456", "archivo local")
