"""Capitales decorativas: se detectan, se sacan del PDF que traduce BabelDOC y se recomponen."""

import json

import pymupdf
import pytest

from pylore.motor import capitales as cm

LINEAS = ["his adventure begins in media res, with the charac-", "ters awakening deep within the royal",
          "burial vaults where they are set to become", "unwitting sacrifices to the corpse god Mordiggian.",
          "There, they must piece together the clues."]


@pytest.fixture
def pdf_con_capital(tmp_path):
    ruta = tmp_path / "capital.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=300)
    p.insert_text((40, 30), "INTRODUCTION", fontname="hebo", fontsize=14)
    p.insert_text((20, 88), "T", fontname="tibo", fontsize=48)  # la capital ocupa tres líneas
    for i, linea in enumerate(LINEAS):
        p.insert_text((56 if i < 3 else 20, 58 + i * 12), linea, fontname="tiro", fontsize=10)
    p.insert_text((20, 160), "Page 2", fontname="tiro", fontsize=10)
    doc.save(ruta)
    return ruta


def test_detecta_y_prepara(pdf_con_capital, tmp_path):
    destino = tmp_path / "preparado.pdf"
    caps = cm.preparar(pdf_con_capital, destino, [1], tmp_path)
    assert len(caps) == 1
    c = caps[0]
    assert c.letra == "T" and c.original.startswith("This adventure begins in media res, with the characters awakening")
    with pymupdf.open(destino) as d:
        texto = d[0].get_text()
    assert "INTRODUCTION" in texto and "Page 2" in texto  # el título y el pie se conservan
    assert "adventure" not in texto and "Mordiggian" not in texto  # el párrafo lo compone PyLore
    assert cm.cargar(tmp_path / "no.json") == []
    cm.guardar(caps, tmp_path / "caps.json")
    assert cm.cargar(tmp_path / "caps.json")[0].clave == c.clave


def test_sin_capitales_no_escribe_nada(tmp_path, fabrica_pdf):
    pdf = fabrica_pdf("normal.pdf", ["Un párrafo normal sin capital decorativa."])
    assert cm.preparar(pdf, tmp_path / "x.pdf", [1], tmp_path) == []
    assert not (tmp_path / "x.pdf").exists()


def test_traduccion_y_recomposicion(pdf_con_capital, tmp_path):
    destino = tmp_path / "preparado.pdf"
    c = cm.preparar(pdf_con_capital, destino, [1], tmp_path)[0]
    prompt = cm.prompt_traduccion([c], "Spanish")
    entradas = json.loads(prompt[prompt.rindex("\n\n") + 2:])
    assert entradas == [{"id": 0, "input": c.original}]
    respuesta = json.dumps([{"id": 0, "output": "Esta aventura comienza <i>in media res</i>, con los personajes despertando."}])
    traducciones = cm.leer_traducciones("```json\n" + respuesta + "\n```", [c])
    assert traducciones[c.clave].startswith("Esta aventura")
    assert cm.restaurar(destino, {0: [c]}, traducciones) == 1
    with pymupdf.open(destino) as d:
        texto = " ".join(d[0].get_text().split())
    assert "E" in texto and "sta aventura comienza" in texto and "in media res" in texto
    assert cm.leer_traducciones("no es json", [c]) == {}


def test_primera_letra_y_guiones():
    assert cm._primera_letra("<i>Érase</i> una vez") == ("É", "<i>rase</i> una vez")
    assert cm._sin_tilde("É") == "E"
    lineas = [{"spans": [{"text": "with the charac-", "font": "Times", "flags": 0}]},
              {"spans": [{"text": "ters awakening", "font": "Times", "flags": 0}]}]
    from pylore.motor import texto_pdf

    assert texto_pdf.a_html(lineas) == "with the characters awakening"


def test_capital_ornamental_incluida_y_enmarcada(pdf_con_capital, tmp_path):
    fuente = cm.fuente_capitales_incluida()
    assert fuente is not None and (fuente.parent / "EBGaramond-OFL.txt").is_file()  # la licencia OFL va con la fuente
    assert cm._tiene_dibujo(str(fuente), "D") and not cm._tiene_dibujo(str(fuente), "E")
    destino = tmp_path / "preparado.pdf"
    c = cm.preparar(pdf_con_capital, destino, [1], tmp_path)[0]
    with pymupdf.open(destino) as d:
        assert cm._dibujar_capital(d[0], c, "D") == "EBGaramond-Initials.otf"
        assert cm._dibujar_capital(d[0], c, "E") == "enmarcada"  # ni el PDF ni EB Garamond la tienen dibujada
