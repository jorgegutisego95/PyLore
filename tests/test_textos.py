"""Interfaz en inglés: catálogo completo, plantillas coherentes y textos del servidor traducidos."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

from pylore import textos

RAIZ = Path(__file__).resolve().parents[1]
CATALOGO = RAIZ / "pylore" / "recursos" / "i18n" / "en.json"


def _extractor():
    spec = importlib.util.spec_from_file_location("extraer_textos", RAIZ / "empaquetado" / "extraer_textos.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(autouse=True)
def _volver_al_espanol():
    yield
    textos.fijar_idioma("es")


def test_no_falta_ninguna_traduccion():
    catalogo = {textos.clave(k): v for k, v in json.loads(CATALOGO.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    faltan = sorted(_extractor().todos() - set(catalogo))
    assert not faltan, f"Faltan {len(faltan)} traducciones en en.json (python empaquetado/extraer_textos.py): {faltan[:10]}"
    assert all(v.strip() for v in catalogo.values())


def test_las_plantillas_conservan_sus_variables():
    for es, en in json.loads(CATALOGO.read_text(encoding="utf-8")).items():
        if es.startswith("_"):
            continue
        assert set(re.findall(r"\{\{?\w+\}?\}", es)) == set(re.findall(r"\{\{?\w+\}?\}", en)), es


def test_tr_traduce_y_sustituye():
    assert textos.tr("Traducción terminada.") == "Traducción terminada."
    textos.fijar_idioma("en")
    assert textos.tr("Traducción terminada.") == "Translation finished."
    assert textos.tr("Tramo {k} de {n} terminado", k=2, n=5) == "Chunk 2 of 5 finished"
    assert textos.tr("{n} marcador(es) interno(s) sin resolver (p. ej. {{v1}}).", n=3) == "3 unresolved internal marker(s) (e.g. {v1})."
    assert textos.tr("Texto que no está en el catálogo") == "Texto que no está en el catálogo"


@pytest.mark.parametrize("nombre", ["es_ES.UTF-8", "es-419", "Spanish_Spain", "spanish_Mexico.1252", "Español"])
def test_reconoce_el_espanol_tambien_con_nombres_de_windows(nombre):
    assert textos.es_espanol(nombre)


@pytest.mark.parametrize("nombre", ["en_US.UTF-8", "English_United States", "Estonian_Estonia", "fr_FR"])
def test_otros_idiomas(nombre):
    assert not textos.es_espanol(nombre)  # «Estonian» también empieza por «es»


def test_windows_en_espanol(monkeypatch):
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(textos.sys, "platform", "win32")
    monkeypatch.setattr(textos, "_idioma_windows", lambda: "es_ES")
    assert textos.idioma_del_sistema() == "es"
    monkeypatch.setattr(textos, "_idioma_windows", lambda: None)
    monkeypatch.setattr(textos.locale, "getlocale", lambda: ("Spanish_Spain", "cp1252"))
    assert textos.idioma_del_sistema() == "es"


@pytest.mark.parametrize(("lang", "esperado"), [("es_ES.UTF-8", "es"), ("en_GB.UTF-8", "en"), ("fr_FR.UTF-8", "en")])
def test_idioma_automatico_segun_el_sistema(monkeypatch, lang, esperado):
    for var in ("LC_ALL", "LC_MESSAGES", "LANGUAGE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", lang)
    assert textos.resolver("auto") == esperado
    assert textos.resolver("xx") == "es"


def test_servidor_en_ingles(carpeta_app):
    from fastapi.testclient import TestClient

    from pylore.trabajos import GestorTrabajos
    from pylore.web.servidor import crear_app

    c = TestClient(crear_app(GestorTrabajos(carpeta_app / "datos"), 8765))
    cab = {"X-PyLore": "1"}
    assert 'window.PYLORE_IDIOMA="es"' in c.get("/api/i18n.js").text.replace(" ", "")
    assert c.put("/api/ajustes", headers=cab, json={"idioma_interfaz": "en"}).status_code == 200
    js = c.get("/api/i18n.js").text
    assert '"Traducir a": "Translate into"' in js.replace('":"', '": "')
    r = c.post("/api/trabajos/no-existe/cancelar", headers=cab)
    assert r.json()["detail"] in ("That job cannot be found.", "That job can no longer be cancelled.")
    assert c.put("/api/ajustes", headers=cab, json={"idioma_interfaz": "klingon"}).json()["detail"] == "Invalid interface language."
