"""Tablas con filetes horizontales: se detectan por celdas, se sacan del PDF y se recomponen."""

import json

import pymupdf
import pytest

from pylore.engine import tables as tm

FILAS = [("3 or less", ["The character is lost forever", "in the underworld."]),
         ("4-5", ["The PC rises with a permanent", "loss of 1d3 points."]),
         ("6-7", ["Reroll the occupation."]),
         ("8-9", ["Reroll the luck score."])]


@pytest.fixture
def pdf_con_tabla(tmp_path):
    ruta = tmp_path / "tabla.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=320, height=320)
    p.insert_text((40, 30), "Roll", fontname="tibo", fontsize=10)
    p.insert_text((100, 30), "Result", fontname="tibo", fontsize=10)
    y = 36
    for tirada, lineas in FILAS:
        p.draw_line((40, y), (300, y), width=0.5)
        p.insert_text((40, y + 11), tirada, fontname="tibo", fontsize=10)
        for i, linea in enumerate(lineas):
            p.insert_text((100, y + 11 + i * 12), linea, fontname="tiro", fontsize=10)
        y += 6 + 12 * len(lineas)
    p.insert_text((40, 250), "A normal paragraph after the table.", fontname="tiro", fontsize=10)
    doc.save(ruta)
    return ruta


def test_detecta_celdas(pdf_con_tabla, tmp_path):
    destino = tmp_path / "preparado.pdf"
    ts = tm.preparar(pdf_con_tabla, destino, [1])
    assert len(ts) == 1
    celdas = {(c.fila, c.columna): c.original for c in ts[0].celdas}
    assert celdas[(0, 0)] == "<b>Roll</b>" and celdas[(0, 1)] == "<b>Result</b>"
    assert celdas[(1, 1)] == "The character is lost forever in the underworld."
    assert celdas[(4, 0)] == "<b>8-9</b>" and celdas[(4, 1)] == "Reroll the luck score."  # la última fila, sin filete debajo
    with pymupdf.open(destino) as d:
        texto = d[0].get_text()
        assert len([x for x in d[0].get_drawings() if x["rect"].height < 2]) >= 4  # los filetes se quedan
    assert "Reroll" not in texto and "normal paragraph" in texto
    tm.guardar(ts, tmp_path / "t.json")
    assert tm.cargar(tmp_path / "t.json")[0].celdas == ts[0].celdas
    assert tm.cargar(tmp_path / "no.json") == []


def test_sin_tabla_no_escribe_nada(tmp_path, fabrica_pdf):
    pdf = fabrica_pdf("normal.pdf", ["Un párrafo normal.", "Otro párrafo."])
    assert tm.preparar(pdf, tmp_path / "x.pdf", [1]) == []
    assert not (tmp_path / "x.pdf").exists()


def test_traduce_y_recompone(pdf_con_tabla, tmp_path):
    destino = tmp_path / "preparado.pdf"
    ts = tm.preparar(pdf_con_tabla, destino, [1])
    prompt = tm.prompt_traduccion(ts, "Spanish")
    entradas = json.loads(prompt[prompt.rindex("\n\n") + 2:])
    assert len(entradas) == len(ts[0].celdas)
    salida = {e["id"]: e["input"].replace("Roll", "Tirada").replace("Result", "Resultado") for e in entradas}
    salida.pop(entradas[-1]["id"])  # una celda que el modelo no devuelve se queda en el original
    respuesta = json.dumps([{"id": k, "output": v} for k, v in salida.items()])
    traducciones = tm.leer_traducciones(respuesta, ts)
    assert tm.restaurar(destino, {0: ts}, traducciones) == 1
    with pymupdf.open(destino) as d:
        texto = " ".join(d[0].get_text().split())
    assert "Tirada" in texto and "Resultado" in texto and "Reroll the luck score." in texto
    assert tm.leer_traducciones("nada", ts) == {}


def test_linea_con_dos_columnas_se_parte():
    ln = {"bbox": (67, 316, 581, 334), "spans": [
        {"text": "Knight ", "bbox": (67, 320, 89, 334)},
        {"text": "* Summons", "bbox": (107, 316, 581, 328)}]}
    trozos = tm._partir_por_columnas(ln, [33, 66, 107])
    assert [t["spans"][0]["text"] for t in trozos] == ["Knight ", "* Summons"]
    assert trozos[1]["bbox"][0] == 107
