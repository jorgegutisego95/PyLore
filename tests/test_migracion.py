"""Versión portable de Windows: guarda junto al programa y puede traerse los datos de la versión
instalable o de las anteriores (los de la carpeta del usuario y los PDF de «Documentos/PyLore»).

Aquí se mueven datos del usuario: nada se borra hasta que todo está copiado, ningún PDF se pisa y la
cola y el historial quedan apuntando a donde están ahora los archivos."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pylore import config, migracion, system
from pylore.jobs import GestorTrabajos
from pylore.web.server import crear_app

CABECERA = {"X-PyLore": "1"}


@pytest.fixture
def equipo(tmp_path, monkeypatch):
    """Un PyLore portable empaquetado y, aparte, las carpetas que usa la versión instalada."""
    programa, usuario, documentos = tmp_path / "portable", tmp_path / "AppData" / "PyLore", tmp_path / "Documentos" / "PyLore"
    programa.mkdir()
    (programa / "portable.txt").write_text("", encoding="utf-8")
    monkeypatch.setattr(system, "carpeta_app", lambda: programa)
    monkeypatch.setattr(system, "esta_empaquetado", lambda: True)
    monkeypatch.setattr(system, "es_windows", lambda: True)
    monkeypatch.setattr(system, "carpeta_usuario_instalada", lambda: usuario)
    monkeypatch.setattr(system, "biblioteca_instalada", lambda: documentos)
    return programa, usuario, documentos


def _escribir(ruta: Path, contenido) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido if isinstance(contenido, str) else json.dumps(contenido), encoding="utf-8")
    return ruta


def _leer(ruta: Path):
    return json.loads(ruta.read_text(encoding="utf-8"))


def _foto(*raices: Path) -> dict[str, bytes]:
    return {str(f): f.read_bytes() for r in raices for f in sorted(r.rglob("*")) if f.is_file()}


def _datos_instalados(usuario: Path, documentos: Path) -> None:
    pdf = _escribir(documentos / "Manual.pdf", "original")
    mono = _escribir(documentos / "traducidos" / "Manual-es.pdf", "traducido")
    parcial = _escribir(usuario / "data" / "jobs" / "abc" / "partial.pdf", "a medias")
    _escribir(usuario / "data" / "history.json", [{"id": "h1", "pdf": str(pdf), "mono": str(mono), "creado": 2}])
    _escribir(usuario / "data" / "queue.json", {"pausada": False, "trabajos": [
        {"id": "abc", "pdf": str(pdf), "nombre": "Manual.pdf", "opciones": {}, "estado": "preparado", "parcial": str(parcial)}]})
    _escribir(usuario / "data" / "settings.json", {"concurrencia": 7, "version": 3})
    _escribir(usuario / "glossary.csv", "mi;glosario")
    _escribir(usuario / "pylore.log", "registro viejo")
    _escribir(usuario / "window" / "perfil.bin", "navegador")
    _escribir(usuario / "data" / "update" / "install.log", "resto")


def test_solo_es_portable_con_la_marca_y_pudiendo_escribir(equipo, monkeypatch):
    programa, usuario, _ = equipo
    assert system.es_portable() and system.carpeta_usuario() == programa
    assert system.carpeta_biblioteca() == programa / "manuales"
    monkeypatch.setattr(system, "_se_puede_escribir_en", lambda _c: False)  # p. ej. en «Archivos de programa»
    assert not system.es_portable() and system.carpeta_usuario() == usuario
    monkeypatch.undo()


def test_sin_datos_que_traer_no_se_ofrece(equipo):
    programa, usuario, documentos = equipo
    assert migracion.disponible() and not migracion.hay_datos()
    _escribir(usuario / "pylore.log", "x")
    _escribir(usuario / "window" / "perfil.bin", "x")
    _escribir(usuario / "data" / "update" / "install.log", "x")
    assert not migracion.hay_datos()  # solo restos: no hay nada del usuario
    _escribir(usuario / "data" / "history.json", [])
    assert migracion.hay_datos()
    (programa / "portable.txt").unlink()  # la instalada y las demás no ofrecen migrar
    assert not migracion.disponible() and not migracion.hay_datos()


def test_migrar_mueve_todo_y_corrige_las_rutas(equipo):
    programa, usuario, documentos = equipo
    _datos_instalados(usuario, documentos)
    res = migracion.migrar()
    assert res.pendientes == 0 and res.movidos >= 6
    assert (programa / "manuales" / "Manual.pdf").read_text() == "original"
    assert (programa / "manuales" / "traducidos" / "Manual-es.pdf").read_text() == "traducido"
    h = _leer(programa / "data" / "history.json")
    assert h == [{"id": "h1", "pdf": str(programa / "manuales" / "Manual.pdf"),
                  "mono": str(programa / "manuales" / "traducidos" / "Manual-es.pdf"), "creado": 2}]
    t = _leer(programa / "data" / "queue.json")["trabajos"][0]
    assert t["parcial"] == str(programa / "data" / "jobs" / "abc" / "partial.pdf") and Path(t["parcial"]).is_file()
    assert config.cargar_ajustes().concurrencia == 7
    assert (programa / "glossary.csv").read_text() == "mi;glosario"
    assert (programa / "data" / "logs-anteriores" / "pylore.log").read_text() == "registro viejo"
    # En el origen solo queda lo que no es del usuario.
    assert sorted(p.name for p in usuario.rglob("*") if p.is_file()) == ["install.log", "perfil.bin"]
    assert not documentos.exists() and not migracion.hay_datos()


def test_lo_que_ya_habia_en_el_portable_no_se_pierde(equipo):
    programa, usuario, documentos = equipo
    _datos_instalados(usuario, documentos)
    _escribir(programa / "manuales" / "Manual.pdf", "otro manual distinto")
    _escribir(programa / "data" / "history.json", [{"id": "p1", "pdf": "x.pdf", "creado": 1}])
    _escribir(programa / "data" / "settings.json", {"concurrencia": 2, "version": 3})
    migracion.migrar()
    assert (programa / "manuales" / "Manual.pdf").read_text() == "otro manual distinto"  # un PDF nunca se pisa
    assert (programa / "manuales" / "Manual (2).pdf").read_text() == "original"
    h = _leer(programa / "data" / "history.json")
    assert [x["id"] for x in h] == ["h1", "p1"] and h[0]["pdf"] == str(programa / "manuales" / "Manual (2).pdf")
    # Los ajustes traídos mandan; los que había quedan guardados al lado.
    assert config.cargar_ajustes().concurrencia == 7
    assert _leer(programa / "data" / "settings.json.antes-de-migrar")["concurrencia"] == 2
    assert not (programa / "data" / "history.json.antes-de-migrar").exists()  # el historial se une, no se sustituye


def test_si_la_copia_falla_no_cambia_nada(equipo, monkeypatch):
    programa, usuario, documentos = equipo
    _datos_instalados(usuario, documentos)
    _escribir(programa / "data" / "settings.json", {"concurrencia": 2, "version": 3})
    antes = _foto(programa, usuario, documentos)
    copiar, veces = migracion.shutil.copy2, []

    def disco_lleno(origen, destino, **k):
        veces.append(origen)
        if len(veces) == 5:
            Path(destino).write_bytes(b"a med")
            raise OSError("no queda espacio")
        return copiar(origen, destino, **k)

    monkeypatch.setattr(migracion.shutil, "copy2", disco_lleno)
    with pytest.raises(OSError):
        migracion.migrar()
    assert _foto(programa, usuario, documentos) == antes


def test_un_portable_descomprimido_dentro_de_documentos_no_se_copia_a_si_mismo(equipo, monkeypatch):
    _, usuario, documentos = equipo
    programa = documentos / "PyLore"
    _escribir(programa / "portable.txt", "")
    _escribir(programa / "PyLore.exe", "exe")
    monkeypatch.setattr(system, "carpeta_app", lambda: programa)
    _datos_instalados(usuario, documentos)
    migracion.migrar()
    assert (programa / "PyLore.exe").read_text() == "exe" and (programa / "manuales" / "Manual.pdf").is_file()
    assert not (programa / "manuales" / "PyLore").exists()


# ─── La ventana de aviso y el botón de Ajustes ────────────────────────────────────────────────
@pytest.fixture
def cliente(equipo):
    programa, *_ = equipo
    gestor = GestorTrabajos(programa / "data")
    return TestClient(crear_app(gestor, 8765)), gestor, equipo


def _estado(c):
    return c.get("/api/estado").json()["migracion"]


def test_al_decir_que_no_se_respeta_la_casilla(cliente):
    c, _, (programa, usuario, documentos) = cliente
    _datos_instalados(usuario, documentos)
    assert _estado(c) == {"disponible": True, "hay_datos": True, "preguntar": True, "importar": False}
    antes = _foto(usuario, documentos)
    assert c.post("/api/migracion", headers=CABECERA, json={"migrar": False, "comprobar": True}).status_code == 200
    assert _foto(usuario, documentos) == antes
    assert _estado(c)["preguntar"] is False and config.cargar_ajustes().avisar_migracion  # al volver a abrir, sí
    c.post("/api/migracion", headers=CABECERA, json={"migrar": False, "comprobar": False})
    assert not config.cargar_ajustes().avisar_migracion and _estado(c)["hay_datos"]  # el botón sigue activo


def test_al_decir_que_si_los_trabajos_aparecen_sin_reiniciar(cliente):
    c, gestor, (_, usuario, documentos) = cliente
    _datos_instalados(usuario, documentos)
    r = c.post("/api/migracion", headers=CABECERA, json={"migrar": True, "comprobar": False})
    assert r.status_code == 200, r.text
    assert gestor.obtener("abc") is not None and [x["id"] for x in gestor.historial()] == ["h1"]
    assert not config.cargar_ajustes().avisar_migracion and config.cargar_ajustes().concurrencia == 7
    assert _estado(c) == {"disponible": True, "hay_datos": False, "preguntar": False, "importar": False}


def test_no_se_migra_con_una_traduccion_en_marcha(cliente, fabrica_pdf):
    c, gestor, (_, usuario, documentos) = cliente
    _datos_instalados(usuario, documentos)
    from pylore.engine.pipeline import OpcionesTraduccion

    gestor.anadir(fabrica_pdf("Otro.pdf", ["Text"]), OpcionesTraduccion())
    antes = _foto(usuario, documentos)
    r = c.post("/api/migracion", headers=CABECERA, json={"migrar": True, "comprobar": True})
    assert r.status_code == 409 and _foto(usuario, documentos) == antes


# ─── La instalada importa de una portable ─────────────────────────────────────────────────────
@pytest.fixture
def instalada(equipo, tmp_path, monkeypatch):
    """PyLore instalado y, en una memoria, una portable que antes estaba en otra ruta."""
    _, usuario, documentos = equipo
    programa = tmp_path / "Programs" / "PyLore"
    _escribir(programa / "unins000.exe", "exe")
    monkeypatch.setattr(system, "carpeta_app", lambda: programa)
    usb, antes = tmp_path / "usb" / "PyLore", tmp_path / "otra letra" / "PyLore"
    _escribir(usb / "portable.txt", "")
    _escribir(usb / "PyLore.exe", "exe")
    _escribir(usb / "_internal" / "base.zip", "programa")
    _escribir(usb / "manuales" / "Manual.pdf", "original")
    _escribir(usb / "manuales" / "traducidos" / "Manual-es.pdf", "traducido")
    _escribir(usb / "data" / "location.txt", str(antes))
    _escribir(usb / "data" / "history.json", [
        {"id": "h1", "pdf": str(antes / "manuales" / "Manual.pdf"), "mono": str(antes / "manuales" / "traducidos" / "Manual-es.pdf")}])
    _escribir(usb / "glossary.csv", "mi;glosario")
    return programa, usuario, documentos, usb


def test_importar_copia_los_datos_y_deja_la_portable_como_estaba(instalada):
    _, usuario, documentos, usb = instalada
    assert migracion.puede_importar() and not migracion.disponible()
    antes = _foto(usb)
    res = migracion.importar(usb.parent)  # vale elegir la carpeta que contiene «PyLore»
    assert res.movidos == 4 and _foto(usb) == antes
    h = _leer(usuario / "data" / "history.json")[0]
    assert h["pdf"] == str(documentos / "Manual.pdf") and h["mono"] == str(documentos / "traducidos" / "Manual-es.pdf")
    assert (usuario / "glossary.csv").read_text() == "mi;glosario"
    assert not (usuario / "_internal").exists() and not (usuario / "PyLore.exe").exists()  # solo los datos
    assert not (usuario / "data" / "location.txt").exists()


def test_importar_rechaza_una_carpeta_que_no_es_una_portable(instalada, tmp_path):
    programa, usuario, *_ = instalada
    (tmp_path / "cualquiera" / "data").mkdir(parents=True)
    for mala in (tmp_path / "cualquiera", programa, tmp_path / "no existe"):
        with pytest.raises(ValueError):
            migracion.importar(mala)
    assert not usuario.exists() or not any(usuario.rglob("*.json"))


def test_una_portable_movida_sigue_abriendo_sus_traducciones(equipo, tmp_path):
    programa, *_ = equipo
    antes = tmp_path / "antes" / "PyLore"
    _escribir(programa / "data" / "location.txt", str(antes))
    _escribir(programa / "data" / "history.json", [{"id": "h1", "pdf": str(antes / "manuales" / "M.pdf"), "mono": "C:/fuera/M-es.pdf"}])
    migracion.reubicar()
    h = _leer(programa / "data" / "history.json")[0]
    assert h["pdf"] == str(programa / "manuales" / "M.pdf") and h["mono"] == "C:/fuera/M-es.pdf"
    assert (programa / "data" / "location.txt").read_text(encoding="utf-8") == str(programa)


@pytest.mark.parametrize("marca", ["portable.txt", "unins000.exe"])
def test_en_linux_y_macos_no_sale_ningun_boton(equipo, monkeypatch, marca):
    programa, *_ = equipo
    (programa / "portable.txt").unlink()
    _escribir(programa / marca, "")
    monkeypatch.setattr(system, "es_windows", lambda: False)
    assert not migracion.disponible() and not migracion.puede_importar()


def test_la_api_de_importar_abre_el_selector_de_carpeta(instalada):
    programa, usuario, _, usb = instalada
    gestor = GestorTrabajos(usuario / "data")
    app = crear_app(gestor, 8765)
    c = TestClient(app)
    assert c.get("/api/estado").json()["migracion"] == {"disponible": False, "hay_datos": False, "preguntar": False, "importar": True}
    # En el navegador no hay selector de carpetas: la interfaz pide la ruta.
    assert c.post("/api/migracion/importar", headers=CABECERA, json={}).json() == {"pedir": True}
    app.state.dialogo_carpeta = lambda: None  # se cierra el selector sin elegir
    assert c.post("/api/migracion/importar", headers=CABECERA, json={}).json() == {"cancelado": True}
    app.state.dialogo_carpeta = lambda: str(usb)
    r = c.post("/api/migracion/importar", headers=CABECERA, json={})
    assert r.status_code == 200 and r.json()["movidos"] == 4 and [x["id"] for x in gestor.historial()] == ["h1"]
    assert c.post("/api/migracion/importar", headers=CABECERA, json={"carpeta": str(programa)}).status_code == 400


def test_una_portable_descomprimida_como_la_biblioteca_antigua_no_se_mueve_a_si_misma(equipo, monkeypatch):
    """Al descomprimir el zip en «Documentos», la carpeta del programa es «Documentos/PyLore»."""
    _, usuario, documentos = equipo
    monkeypatch.setattr(system, "carpeta_app", lambda: documentos)
    for nombre in ("portable.txt", "PyLore.exe", "_internal/base.zip", "Manual.pdf"):
        _escribir(documentos / nombre, nombre)
    _escribir(usuario / "glossary.csv", "mi;glosario")
    res = migracion.migrar()
    assert res.movidos == 1 and (documentos / "glossary.csv").read_text() == "mi;glosario"
    for nombre in ("PyLore.exe", "_internal/base.zip", "Manual.pdf"):
        assert (documentos / nombre).is_file()
    assert not (documentos / "manuales" / "PyLore.exe").exists()


def test_la_marca_vale_dentro_de__internal_y_junto_al_ejecutable_de_la_0_7_0(equipo):
    programa, usuario, _ = equipo
    (programa / "portable.txt").unlink()
    assert not system.es_portable() and system.carpeta_usuario() == usuario
    _escribir(programa / "_internal" / "portable.txt", "")
    assert system.es_portable() and system.carpeta_usuario() == programa
    (programa / "_internal" / "portable.txt").unlink()
    _escribir(programa / "portable.txt", "")  # las portables ya publicadas
    assert system.es_portable()
