"""Idiomas de destino e interfaz en inglés: catálogo completo, plantillas coherentes y textos del
servidor traducidos.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from pylore import i18n, pdftools, system
from pylore.engine.pipeline import OpcionesTraduccion, rutas_salida

# ─── idiomas ───────────────────────────────────────────────────────────────────────────────────

def test_catalogo_y_normalizacion():
    assert i18n.destino("PT_br").codigo == "pt-BR"
    assert i18n.destino(None).codigo == "es"
    assert i18n.destino("zh-cn").cjk
    with pytest.raises(ValueError):
        i18n.destino("ar")
    assert i18n.mismo_idioma("pt", "pt-BR") and not i18n.mismo_idioma("es", "en")
    assert OpcionesTraduccion().lang_out == "es"


def test_nombres_de_salida_por_idioma(tmp_path: Path):
    pdf = tmp_path / "Manual.pdf"
    mono, dual = rutas_salida(pdf, None, "pt-BR")
    assert (mono.name, dual.name) == ("Manual-pt-br.pdf", "Manual-pt-br-bilingue.pdf")
    assert rutas_salida(pdf, "1-2")[0].name == "Manual.p1-2-es.pdf"
    assert system.es_salida_generada(dual) and system.es_salida_generada(mono)  # están en «traducidos/»
    assert system.es_salida_generada(tmp_path / "Otro-ja-bilingue.pdf")
    assert not system.es_salida_generada(tmp_path / "Manual-en.pdf")  # un PDF del usuario con ese nombre sí se traduce


@pytest.mark.parametrize(("texto", "idioma"), [
    ("The rules of the game are simple and you can play with your friends", "en"),
    ("これはテストです。日本語の文章", "ja"), ("这是一个测试文本，用于检测语言", "zh"), ("이것은 테스트입니다", "ko"),
    ("Это тестовый текст на русском языке", "ru"), ("Le jeu est simple et vous pouvez jouer avec vos amis", "fr"),
])
def test_deteccion_del_origen(texto, idioma):
    assert pdftools.detectar_idioma(texto) == idioma


def test_verificacion_no_marca_truncado_en_cjk():
    original = "The adventurers enter the flooded crypt and find a strange altar covered in runes. " * 5
    chino = "冒险者进入被淹没的地下墓穴，发现一座刻满符文的奇怪祭坛。" * 5
    assert not pdftools.analizar_pagina(1, original, chino, "en", "zh-CN").motivos
    assert pdftools.analizar_pagina(1, original, "Los aventureros entran.", "en", "es").motivos



# ─── textos ────────────────────────────────────────────────────────────────────────────────────

RAIZ = Path(__file__).resolve().parents[1]
CATALOGO = RAIZ / "pylore" / "resources" / "i18n" / "en.json"


def _extractor():
    spec = importlib.util.spec_from_file_location("i18n_tool", RAIZ / "packaging" / "i18n_tool.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(autouse=True)
def _volver_al_espanol():
    yield
    i18n.fijar_idioma("es")


def test_no_falta_ninguna_traduccion():
    catalogo = {i18n.clave(k): v for k, v in json.loads(CATALOGO.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    faltan = sorted(_extractor().todos() - set(catalogo))
    assert not faltan, f"Faltan {len(faltan)} traducciones en en.json (python packaging/i18n_tool.py): {faltan[:10]}"
    assert all(v.strip() for v in catalogo.values())


def test_las_plantillas_conservan_sus_variables():
    for es, en in json.loads(CATALOGO.read_text(encoding="utf-8")).items():
        if es.startswith("_"):
            continue
        assert set(re.findall(r"\{\{?\w+\}?\}", es)) == set(re.findall(r"\{\{?\w+\}?\}", en)), es


def test_tr_traduce_y_sustituye():
    assert i18n.tr("Traducción terminada.") == "Traducción terminada."
    i18n.fijar_idioma("en")
    assert i18n.tr("Traducción terminada.") == "Translation finished."
    assert i18n.tr("Tramo {k} de {n} terminado", k=2, n=5) == "Chunk 2 of 5 finished"
    assert i18n.tr("{n} marcador(es) interno(s) sin resolver (p. ej. {{v1}}).", n=3) == "3 unresolved internal marker(s) (e.g. {v1})."
    assert i18n.tr("Texto que no está en el catálogo") == "Texto que no está en el catálogo"


@pytest.mark.parametrize("nombre", ["es_ES.UTF-8", "es-419", "Spanish_Spain", "spanish_Mexico.1252", "Español"])
def test_reconoce_el_espanol_tambien_con_nombres_de_windows(nombre):
    assert i18n.es_espanol(nombre)


@pytest.mark.parametrize("nombre", ["en_US.UTF-8", "English_United States", "Estonian_Estonia", "fr_FR"])
def test_otros_idiomas(nombre):
    assert not i18n.es_espanol(nombre)  # «Estonian» también empieza por «es»


def test_windows_en_espanol(monkeypatch):
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(i18n.sys, "platform", "win32")
    monkeypatch.setattr(i18n, "_idioma_windows", lambda: "es_ES")
    assert i18n.idioma_del_sistema() == "es"
    monkeypatch.setattr(i18n, "_idioma_windows", lambda: None)
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: ("Spanish_Spain", "cp1252"))
    assert i18n.idioma_del_sistema() == "es"


@pytest.mark.parametrize(("lang", "esperado"), [("es_ES.UTF-8", "es"), ("en_GB.UTF-8", "en"), ("fr_FR.UTF-8", "en")])
def test_idioma_automatico_segun_el_sistema(monkeypatch, lang, esperado):
    for var in ("LC_ALL", "LC_MESSAGES", "LANGUAGE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", lang)
    assert i18n.resolver("auto") == esperado
    assert i18n.resolver("xx") == "es"


def test_servidor_en_ingles(carpeta_app):
    from fastapi.testclient import TestClient

    from pylore.jobs import GestorTrabajos
    from pylore.web.server import crear_app

    c = TestClient(crear_app(GestorTrabajos(carpeta_app / "data"), 8765))
    cab = {"X-PyLore": "1"}
    assert 'window.PYLORE_IDIOMA="es"' in c.get("/api/i18n.js").text.replace(" ", "")
    assert c.put("/api/ajustes", headers=cab, json={"idioma_interfaz": "en"}).status_code == 200
    js = c.get("/api/i18n.js").text
    assert '"Traducir a": "Translate into"' in js.replace('":"', '": "')
    r = c.post("/api/trabajos/no-existe/cancelar", headers=cab)
    assert r.json()["detail"] in ("That job cannot be found.", "That job can no longer be cancelled.")
    assert c.put("/api/ajustes", headers=cab, json={"idioma_interfaz": "klingon"}).json()["detail"] == "Invalid interface language."


def test_app_js_no_usa_t_cuando_t_es_un_trabajo():
    """En las funciones cuyo parámetro se llama `t` (un trabajo), `t("…")` no traduce: hay que usar tx()."""
    import re

    codigo = (RAIZ / "pylore" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    errores = []
    for m in re.finditer(r"function\s+(\w+)\s*\(([^)]*)\)\s*\{", codigo):
        if "t" not in [p.split("=")[0].strip() for p in m.group(2).split(",")]:
            continue
        cuerpo = codigo[m.end():codigo.find("\n}\n", m.end())]
        for uso in re.finditer(r"(?<![\w.])t\(", cuerpo):
            errores.append(f"{m.group(1)}: línea {codigo[:m.end()].count(chr(10)) + 1 + cuerpo[:uso.start()].count(chr(10))}")
    assert not errores, errores
