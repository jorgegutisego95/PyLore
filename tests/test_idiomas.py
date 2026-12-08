from pathlib import Path

import pytest

from pylore import idiomas, pdfutil, rutas, verificacion
from pylore.motor.babeldoc_motor import OpcionesTraduccion, rutas_salida


def test_catalogo_y_normalizacion():
    assert idiomas.destino("PT_br").codigo == "pt-BR"
    assert idiomas.destino(None).codigo == "es"
    assert idiomas.destino("zh-cn").cjk
    with pytest.raises(ValueError):
        idiomas.destino("ar")
    assert idiomas.mismo_idioma("pt", "pt-BR") and not idiomas.mismo_idioma("es", "en")
    assert OpcionesTraduccion().lang_out == "es"


def test_nombres_de_salida_por_idioma(tmp_path: Path):
    pdf = tmp_path / "Manual.pdf"
    mono, dual = rutas_salida(pdf, None, "pt-BR")
    assert (mono.name, dual.name) == ("Manual-pt-br.pdf", "Manual-pt-br-bilingue.pdf")
    assert rutas_salida(pdf, "1-2")[0].name == "Manual.p1-2-es.pdf"
    assert rutas.es_salida_generada(dual) and rutas.es_salida_generada(mono)  # están en «traducidos/»
    assert rutas.es_salida_generada(tmp_path / "Otro-ja-bilingue.pdf")
    assert not rutas.es_salida_generada(tmp_path / "Manual-en.pdf")  # un PDF del usuario con ese nombre sí se traduce


@pytest.mark.parametrize(("texto", "idioma"), [
    ("The rules of the game are simple and you can play with your friends", "en"),
    ("これはテストです。日本語の文章", "ja"), ("这是一个测试文本，用于检测语言", "zh"), ("이것은 테스트입니다", "ko"),
    ("Это тестовый текст на русском языке", "ru"), ("Le jeu est simple et vous pouvez jouer avec vos amis", "fr"),
])
def test_deteccion_del_origen(texto, idioma):
    assert pdfutil.detectar_idioma(texto) == idioma


def test_verificacion_no_marca_truncado_en_cjk():
    original = "The adventurers enter the flooded crypt and find a strange altar covered in runes. " * 5
    chino = "冒险者进入被淹没的地下墓穴，发现一座刻满符文的奇怪祭坛。" * 5
    assert not verificacion.analizar_pagina(1, original, chino, "en", "zh-CN").motivos
    assert verificacion.analizar_pagina(1, original, "Los aventureros entran.", "en", "es").motivos
