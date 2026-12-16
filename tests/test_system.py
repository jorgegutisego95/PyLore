"""Programas externos con el entorno limpio (sin las bibliotecas de la AppImage).

Ventana propia: el parche de pywebview evita que PyLore se cierre al pedir un permiso.
"""

from __future__ import annotations

import os

import pytest

from pylore import system

# ─── sistema ───────────────────────────────────────────────────────────────────────────────────

def test_quita_lo_del_paquete():
    paquete = os.path.join(os.sep, "tmp", ".mount_PyLore", "usr", "lib", "pylore", "_internal")
    env = {
        "LD_LIBRARY_PATH": os.pathsep.join([os.path.join(paquete, "PyQt6", "Qt6", "lib"), paquete]),
        "PATH": os.pathsep.join([paquete, os.path.join(os.sep, "usr", "bin")]),
        "QT_PLUGIN_PATH": os.path.join(paquete, "PyQt6", "Qt6", "plugins"),
        "SSL_CERT_FILE": os.path.join(paquete, "certifi", "cacert.pem"),
        "HOME": os.path.join(os.sep, "home", "jorge"),
    }
    limpio = system.entorno_externo(env, [os.path.dirname(os.path.dirname(paquete))])
    assert "LD_LIBRARY_PATH" not in limpio and "QT_PLUGIN_PATH" not in limpio and "SSL_CERT_FILE" not in limpio
    assert limpio["PATH"] == os.path.join(os.sep, "usr", "bin") and limpio["HOME"] == env["HOME"]


def test_recupera_el_valor_original():
    paquete = os.path.join(os.sep, "opt", "paquete")
    env = {"LD_LIBRARY_PATH": os.pathsep.join([paquete, "/usr/local/lib"]), "LD_LIBRARY_PATH_ORIG": "/usr/local/lib"}
    assert system.entorno_externo(env, [paquete])["LD_LIBRARY_PATH"] == "/usr/local/lib"


def test_sin_paquete_no_cambia_nada():
    env = {"LD_LIBRARY_PATH": "/usr/lib", "PATH": "/usr/bin"}
    assert system.entorno_externo(env, []) == env



# ─── ventana ───────────────────────────────────────────────────────────────────────────────────

def test_parche_de_permisos_de_pywebview():
    # exc_type=ImportError: también se salta si Qt existe pero faltan bibliotecas del sistema
    # (en GitHub Actions, Ubuntu sin libEGL.so.1); pytest ≥ 8.2 solo salta sin más ModuleNotFoundError.
    webview_qt = pytest.importorskip("webview.platforms.qt", reason="sin pywebview con Qt", exc_type=ImportError)
    pytest.importorskip("PyQt6.QtWebEngineCore", exc_type=ImportError)
    from pylore import launcher

    launcher._parchear_permisos_qt()
    assert webview_qt.BrowserView.WebPage.onFeaturePermissionRequested.__name__ == "denegar"


def test_errores_de_la_ventana_se_registran_en_vez_de_cerrar(caplog):
    from pylore import launcher

    try:
        raise TypeError("fallo simulado en la ventana")
    except TypeError as exc:
        launcher._registrar_error_de_ventana(type(exc), exc, exc.__traceback__)
    assert "Error sin capturar en la ventana" in caplog.text


# ─── Migración de los nombres antiguos (versiones 0.3.0-beta.2 y anteriores) ─────────────────────
def _instalacion_antigua(raiz, fabrica_pdf):
    """Carpeta de usuario tal como la dejaba la beta.2: datos/, trabajos/<id>/ con tramos, etc."""
    import json

    datos = raiz / "datos"
    trabajo = datos / "trabajos" / "abc123"
    trabajo.mkdir(parents=True)
    for nombre in ("tramo0000-mono.pdf", "tramo0001-mono.pdf", "tramo0001-dual.pdf", "parcial.pdf"):
        (trabajo / nombre).write_bytes(fabrica_pdf(f"x-{nombre}", ["pagina"]).read_bytes())
    for nombre in ("firma.json", "capitales.json", "capitales_hechas.json", "capitales_trad.json",
                   "tablas.json", "tablas_hechas.json", "tablas_trad.json"):
        (trabajo / nombre).write_text(json.dumps({"nombre": nombre}), encoding="utf-8")
    (trabajo / "capitales.pdf").write_bytes(b"%PDF-1.4")
    manual = raiz / "manuales" / "Lankhmar.pdf"
    cola = {"pausada": False, "trabajos": [{"id": "abc123", "pdf": str(manual), "estado": "esperando_cuota", "nombre": "Lankhmar.pdf", "opciones": {},
                                            "parcial": str(trabajo / "parcial.pdf"), "paginas_hechas": [1, 2]}]}
    (datos / "cola.json").write_text(json.dumps(cola), encoding="utf-8")
    (datos / "historial.json").write_text(json.dumps([{"id": "viejo", "pdf": str(manual), "mono": str(raiz / "traducidos" / "L-es.pdf")}]),
                                          encoding="utf-8")
    (datos / "ajustes.json").write_text('{"lotes_por_peticion": 8, "modelo": "gemini-3.5-flash"}', encoding="utf-8")
    (datos / "consumo.json").write_text('{"2026-12-09": {}}', encoding="utf-8")
    (datos / "credenciales.json").write_text("{}", encoding="utf-8")
    (datos / "arranque.log").write_text("log\n", encoding="utf-8")
    (raiz / "ventana").mkdir()
    (raiz / "ventana" / "Local Storage").write_text("x", encoding="utf-8")
    (raiz / "glosario.csv").write_text("Lankhmar;Lankhmar;es\n", encoding="utf-8")
    return manual


def test_migra_una_instalacion_antigua(carpeta_app, fabrica_pdf):
    import json

    from pylore import config, system
    from pylore.jobs import GestorTrabajos

    manual = _instalacion_antigua(carpeta_app, fabrica_pdf)
    datos = system.carpeta_datos()
    assert datos == carpeta_app / "data" and not (carpeta_app / "datos").exists()
    assert sorted(p.name for p in datos.iterdir()) == ["credentials.json", "history.json", "jobs", "queue.json",
                                                         "settings.json", "startup.log", "usage.json"]
    trabajo = datos / "jobs" / "abc123"
    assert sorted(p.name for p in trabajo.iterdir()) == [
        "chunk0000-mono.pdf", "chunk0001-dual.pdf", "chunk0001-mono.pdf", "dropcaps.json", "dropcaps.pdf",
        "dropcaps_done.json", "dropcaps_translated.json", "partial.pdf", "signature.json", "tables.json",
        "tables_done.json", "tables_translated.json"]
    assert json.loads((trabajo / "dropcaps_translated.json").read_text())["nombre"] == "capitales_trad.json"
    assert (carpeta_app / "window" / "Local Storage").is_file() and not (carpeta_app / "ventana").exists()
    assert (carpeta_app / "glossary.csv").read_text(encoding="utf-8").startswith("Lankhmar")
    # La cola apunta a la carpeta nueva y el trabajo a medias se recupera tal cual.
    cola = json.loads((datos / "queue.json").read_text(encoding="utf-8"))
    assert cola["trabajos"][0]["parcial"] == str(trabajo / "partial.pdf")
    assert cola["trabajos"][0]["pdf"] == str(manual)  # lo de fuera de la carpeta de datos no cambia
    gestor = GestorTrabajos(datos)
    t = gestor.obtener("abc123")
    assert t is not None and t.parcial == str(trabajo / "partial.pdf") and t.paginas_hechas == [1, 2]
    assert gestor.historial()[0]["mono"] == str(carpeta_app / "traducidos" / "L-es.pdf")
    # Ajustes y consumo se leen de sus archivos nuevos (y los ajustes de la beta.2 pasan a 12 lotes).
    a = config.cargar_ajustes()
    assert a.modelo == "gemini-3.8-flash" and a.lotes_por_peticion == 12  # ajustes v1 → v3 (mejor Flash gratuito)
    assert (datos / "usage.json").read_text(encoding="utf-8") == "{\"2026-12-09\": {}}"


def test_migracion_mezcla_si_ya_existe_la_carpeta_nueva(carpeta_app, fabrica_pdf):
    """El lanzador de Windows (o una versión nueva ya abierta) puede haber creado data/ antes."""
    from pylore import system

    _instalacion_antigua(carpeta_app, fabrica_pdf)
    (carpeta_app / "data").mkdir()
    (carpeta_app / "data" / "startup.log").write_text("nuevo\n", encoding="utf-8")
    datos = system.carpeta_datos()
    assert (datos / "jobs" / "abc123" / "chunk0000-mono.pdf").is_file()
    assert (datos / "queue.json").is_file() and (datos / "settings.json").is_file()
    assert (datos / "startup.log").read_text(encoding="utf-8") == "nuevo\n"  # lo nuevo no se pisa
    assert (datos / "arranque.log").is_file()  # el viejo se conserva con su nombre (no se pierde nada)


def test_migracion_es_idempotente_y_no_toca_instalaciones_nuevas(carpeta_app):
    from pylore import system

    (carpeta_app / "data" / "jobs" / "x").mkdir(parents=True)
    (carpeta_app / "data" / "jobs" / "x" / "chunk0000-mono.pdf").write_bytes(b"%PDF")
    (carpeta_app / "data" / "queue.json").write_text('{"trabajos": []}', encoding="utf-8")
    system.migrar_nombres_antiguos(carpeta_app)
    system.migrar_nombres_antiguos(carpeta_app)
    assert sorted(p.name for p in (carpeta_app / "data").rglob("*")) == ["chunk0000-mono.pdf", "jobs", "queue.json", "x"]


def test_migracion_con_un_fallo_no_rompe_el_arranque(carpeta_app, monkeypatch):
    from pathlib import Path

    from pylore import system

    (carpeta_app / "datos").mkdir()
    (carpeta_app / "datos" / "cola.json").write_text("{esto no es json", encoding="utf-8")
    original = Path.rename

    def rename_falla(self, destino):
        if self.name == "ventana":
            raise PermissionError("en uso")
        return original(self, destino)

    (carpeta_app / "ventana").mkdir()
    monkeypatch.setattr(Path, "rename", rename_falla)
    datos = system.carpeta_datos()  # no lanza
    assert (datos / "queue.json").read_text(encoding="utf-8") == "{esto no es json"
    assert (carpeta_app / "ventana").is_dir()  # se reintentará en el próximo arranque


def test_reemplazar_reintenta_y_avisa_si_sigue_bloqueado(tmp_path, monkeypatch):
    """En Windows, un PDF abierto en Acrobat no se puede sustituir: se reintenta y, si sigue
    bloqueado, error claro sin dejar el temporal por ahí."""
    from pathlib import Path

    from pylore import system

    destino, temporal = tmp_path / "a.pdf", tmp_path / "a.pdf.tmp"
    destino.write_text("viejo")
    temporal.write_text("nuevo")
    original = Path.replace
    fallos = {"n": 2}

    def replace(self, objetivo):
        if fallos["n"]:
            fallos["n"] -= 1
            raise PermissionError("bloqueado")
        return original(self, objetivo)

    monkeypatch.setattr(Path, "replace", replace)
    system.reemplazar(temporal, destino, espera=0)
    assert destino.read_text() == "nuevo" and not temporal.exists()
    temporal.write_text("otra")
    fallos["n"] = 99
    import pytest

    with pytest.raises(system.ArchivoBloqueado):
        system.reemplazar(temporal, destino, intentos=3, espera=0)
    assert destino.read_text() == "nuevo" and not temporal.exists()


def test_al_cerrar_se_pregunta_una_sola_vez(carpeta_app, fabrica_pdf, tmp_path):
    """«Cerrar» o «Actualizar» ya preguntan (y paran la cola): la ventana no vuelve a preguntar al cerrarse."""
    from pylore import launcher
    from pylore.engine.pipeline import OpcionesTraduccion
    from pylore.jobs import GestorTrabajos

    gestor = GestorTrabajos(tmp_path / "cola")
    assert not launcher.preguntar_al_cerrar(gestor)  # nada en marcha
    gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion(), confirmar=False)
    assert launcher.preguntar_al_cerrar(gestor)  # cerrar la ventana con la cola en marcha: se pregunta
    gestor.detener()  # lo que hacen «Cerrar» y «Actualizar» tras su pregunta
    assert not launcher.preguntar_al_cerrar(gestor)
