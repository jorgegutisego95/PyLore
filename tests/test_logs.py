import logging

from pylore import logs

CLAVE = "AIza" + "x" * 35


def test_oculta_claves_conocidas_y_por_patron():
    logs.registrar_secreto("mi-secreto-largo-123")
    texto = f"url?key={CLAVE} otro mi-secreto-largo-123 sk-ant-{'a' * 30}"
    limpio = logs.ocultar_secretos(texto)
    assert CLAVE not in limpio and "mi-secreto-largo-123" not in limpio and "sk-ant-" not in limpio
    assert "«clave oculta»" in limpio


def test_el_registro_no_escribe_la_clave(tmp_path):
    ruta = tmp_path / "prueba.log"
    logs.configurar_registro(ruta)
    logging.getLogger("pylore.test").error("Fallo con clave %s", CLAVE)
    try:
        raise ValueError(f"detalle {CLAVE}")
    except ValueError:
        logging.getLogger("pylore.test").exception("excepción")
    for h in logging.getLogger().handlers:
        h.flush()
    contenido = ruta.read_text(encoding="utf-8")
    assert CLAVE not in contenido
    assert contenido.count("«clave oculta»") >= 2


def test_beta_se_lee_del_numero_de_version():
    for v in ("0.3.0-beta.3", "1.0.0b2", "1.0.0rc1", "2.0.0.dev1", "0.4.0-alpha"):
        assert logs.es_beta(v), v
    for v in ("1.0.0", "0.4.0", "10.2.3"):
        assert not logs.es_beta(v), v


def _niveles(tmp_path, version):
    ruta = tmp_path / f"{version}.log"
    logs.configurar_registro(ruta, version=version)
    logging.getLogger("pylore.test").debug("detalle fino")
    logging.getLogger("pylore.test").info("algo normal")
    for h in logging.getLogger().handlers:
        h.flush()
    return ruta.read_text(encoding="utf-8")


def test_registro_exhaustivo_solo_en_beta(tmp_path):
    beta, estable = _niveles(tmp_path, "0.4.0-beta.1"), _niveles(tmp_path, "0.4.0")
    assert "detalle fino" in beta and "exhaustivo" in beta
    assert "detalle fino" not in estable and "algo normal" in estable


def test_diagnostico_sin_claves_ni_datos_personales(tmp_path, monkeypatch):
    import json
    import zipfile
    from pathlib import Path

    casa = tmp_path / "home" / "anagarcia"
    casa.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: casa)
    monkeypatch.setenv("USER", "anagarcia")
    monkeypatch.setenv("USERNAME", "anagarcia")
    registro = tmp_path / "pylore.log"
    registro.write_text(f"Abriendo {casa}/Documentos/manual.pdf con key={CLAVE} para ana.garcia@ejemplo.com\n"
                        "La usuaria anagarcia pulsó traducir\n", encoding="utf-8")
    ajustes = {"proveedor": "gemini", "modelo": "gemini-x", "api_key": CLAVE, "carpeta_salida": f"{casa}/PyLore"}
    zip_ = logs.crear_diagnostico(tmp_path / "d.zip", registro, ajustes, {"dia": "2026-12-10"},
                                  [{"estado": "terminado", "nombre": "secreto.pdf", "pdf": f"{casa}/secreto.pdf"}], "0.4.0")
    with zipfile.ZipFile(zip_) as z:
        nombres = set(z.namelist())
        todo = "\n".join(z.read(n).decode("utf-8") for n in nombres)
        info = json.loads(z.read("version.json"))
    assert {"version.json", "ajustes.json", "uso.json", "trabajos.json", "pylore.log"} <= nombres
    assert info["pylore"] == "0.4.0" and info["sistema"] and info["python"]
    assert CLAVE not in todo and "anagarcia" not in todo and "ana.garcia@ejemplo.com" not in todo
    assert "secreto.pdf" not in todo  # los trabajos se resumen sin nombres de archivo
    assert "~/Documentos/manual.pdf" in todo and "gemini-x" in todo


def test_un_cierre_de_golpe_deja_rastro_en_el_diagnostico(tmp_path):
    """Un fallo dentro de MuPDF o de la ventana cierra PyLore sin pasar por Python: el registro se
    cortaba sin pistas (la vista previa del tester). Ahora faulthandler lo vuelca en crash.log, que
    viaja en el paquete de diagnóstico."""
    import faulthandler
    import sys
    import zipfile

    registro = tmp_path / "pylore.log"
    registro.write_text("arranque\n", encoding="utf-8")
    try:
        volcado = logs.activar_volcado_fallos(registro)
        assert faulthandler.is_enabled() and volcado == tmp_path / "crash.log"
        faulthandler.dump_traceback(file=logs._VOLCADO)  # lo mismo que escribe al caerse
        logs._VOLCADO.flush()
    finally:
        faulthandler.enable(file=sys.stderr)
    with zipfile.ZipFile(logs.crear_diagnostico(tmp_path / "d.zip", registro, {}, {}, [], "0.6.0")) as z:
        assert "test_un_cierre_de_golpe_deja_rastro" in z.read("crash.log").decode("utf-8")
