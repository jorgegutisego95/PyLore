"""Párrafos que el motor deja sin traducir: se detectan, se traducen aparte y se escriben en su sitio."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest

from pylore.engine import layout, rescue

INGLES = ("Clay Golem: This golem lacks completed limbs and is an inert, roughly human-oid lump of wet clay. "
          "A victim trapped inside it cannot move or act.")
ESPANOL = "La sala está vacía salvo por una mesa de piedra y tres sillas rotas."


def _pagina(doc, parrafos):
    p = doc.new_page(width=400, height=500)
    carpeta, css = layout._fuentes_noto("Serif")
    y = 40
    for texto in parrafos:
        layout.dibujar_texto(p, layout.html_parrafo(texto, 9, 0, css), [pymupdf.Rect(40, y, 300, y + 80)], carpeta)
        y += 120
    return p


def _pdfs(tmp_path: Path) -> tuple[Path, Path]:
    original, mono = tmp_path / "o.pdf", tmp_path / "m.pdf"
    d = pymupdf.open()
    _pagina(d, ["The room is empty except for a stone table and three broken chairs.", INGLES])
    d.save(original)
    d = pymupdf.open()
    _pagina(d, [ESPANOL, INGLES.replace("human-oid", "human- oid")])  # con el guion de partir de otra línea
    d.save(mono)
    return original, mono


def test_detecta_solo_lo_que_sigue_igual(tmp_path):
    original, mono = _pdfs(tmp_path)
    pendientes = rescue.buscar(mono, original, [1])
    assert len(pendientes) == 1 and "Clay Golem" in pendientes[0].html and pendientes[0].indice == 0
    # Nombres, cifras y títulos cortos no cuentan como prosa sin traducir.
    d = pymupdf.open()
    _pagina(d, ["Straw Golem: Init +0; AC 12", "Emirikol the Chaotic"])
    d.save(tmp_path / "cortos.pdf")
    assert rescue.buscar(tmp_path / "cortos.pdf", tmp_path / "cortos.pdf", [1]) == []


def test_prompt_y_lectura(tmp_path):
    original, mono = _pdfs(tmp_path)
    pendientes = rescue.buscar(mono, original, [1])
    prompt = rescue.prompt_traduccion(pendientes, "Spanish")
    entradas = json.loads(prompt.split("\n\n", 1)[1])
    assert entradas == [{"id": pendientes[0].clave, "input": pendientes[0].html}]
    clave = pendientes[0].clave
    respuesta = "```json\n" + json.dumps([{"id": clave, "output": " Gólem de arcilla: inerte. "}, {"id": "otra", "output": "x"}]) + "\n```"
    assert rescue.leer_traducciones(respuesta, pendientes) == {clave: "Gólem de arcilla: inerte."}
    assert rescue.leer_traducciones("no es JSON", pendientes) == {}
    assert rescue.leer_traducciones(json.dumps([{"id": clave, "output": "  "}]), pendientes) == {}


def test_escribe_la_traduccion_en_su_sitio(tmp_path):
    original, mono = _pdfs(tmp_path)
    pendientes = rescue.buscar(mono, original, [1])
    traduccion = ("<b>Gólem de arcilla:</b> este gólem carece de extremidades completas y es un bulto inerte de "
                  "arcilla húmeda. Una víctima atrapada en su interior no puede moverse ni actuar.")
    assert rescue.escribir(mono, pendientes, {pendientes[0].clave: traduccion}) == 1
    texto = pymupdf.open(mono)[0].get_text()
    assert "Gólem de arcilla" in texto and "Clay Golem" not in texto and ESPANOL[:20] in texto
    assert rescue.buscar(mono, original, [1]) == []  # ya no queda nada que rescatar
    assert rescue.escribir(mono, pendientes, {}) == 0


def test_lineas_sueltas_seguidas_forman_un_parrafo(tmp_path):
    """PDF que guarda cada línea en su bloque: las líneas seguidas sin traducir se juntan; una que
    empieza en negrita abre otro párrafo."""
    lineas = [("Clay Golem:", " This golem lacks"), ("", "completed limbs and is an"), ("", "inert lump of wet clay."),
              ("Iron Golem:", " This golem is"), ("", "missing its arms and legs.")]
    d = pymupdf.open()
    p = d.new_page(width=400, height=500)
    y = 60
    for negrita, resto in lineas:
        if negrita:
            p.insert_text((40, y), negrita, fontname="hebo", fontsize=9)
        p.insert_text((40 + pymupdf.get_text_length(negrita, "hebo", 9), y), resto, fontname="helv", fontsize=9)
        y += 11
    d.save(tmp_path / "o.pdf")
    encontrados = rescue.sin_traducir(pymupdf.open(tmp_path / "o.pdf")[0], pymupdf.open(tmp_path / "o.pdf")[0])
    textos = [rescue._normal(h) for _, h, _giro in encontrados]
    assert textos == ["clay golem: this golem lacks completed limbs and is an inert lump of wet clay.",
                      "iron golem: this golem is missing its arms and legs."]


@pytest.mark.parametrize("giro", [90, 270])
def test_texto_girado(tmp_path, giro):
    """Hojas apaisadas: el texto girado sin traducir se detecta, se escribe girado igual y ya no se
    vuelve a detectar. El texto ya traducido no se toca."""
    lineas = ["Clay Golem: This golem lacks completed", "limbs and is an inert, roughly human-",
              "oid lump of wet clay. A victim trapped", "inside it cannot move or act."]
    original, mono = tmp_path / "o.pdf", tmp_path / "m.pdf"
    for ruta, extra in ((original, "The room is empty and dark today."), (mono, "La sala está vacía y oscura hoy.")):
        d = pymupdf.open()
        p = d.new_page(width=400, height=500)
        for k, texto in enumerate(lineas):
            x = 100 + 11 * k if giro == 90 else 300 - 11 * k
            p.insert_text((x, 420 if giro == 90 else 80), texto, fontsize=9, rotate=giro)
        p.insert_text((40, 470), extra, fontsize=9)
        d.save(ruta)
    pendientes = rescue.buscar(mono, original, [1])
    assert len(pendientes) == 1 and pendientes[0].giro == giro
    assert rescue._normal(pendientes[0].html).startswith("clay golem: this golem lacks completed limbs")
    assert "humanoid lump" in rescue._normal(pendientes[0].html)
    nuevo = "<b>Gólem de arcilla:</b> carece de extremidades completas; la víctima no puede moverse ni actuar."
    assert rescue.escribir(mono, pendientes, {pendientes[0].clave: nuevo}) == 1
    pagina = pymupdf.open(mono)[0]
    lineas_nuevas = [ln for b in pagina.get_text("dict")["blocks"] for ln in b.get("lines", [])]
    giradas = [ln for ln in lineas_nuevas if rescue._giro(ln) == giro]
    texto = " ".join(s["text"] for ln in giradas for s in ln["spans"])
    assert "Gólem de arcilla" in texto and "Clay Golem" not in pagina.get_text()
    assert "La sala está vacía" in pagina.get_text()
    assert rescue.buscar(mono, original, [1]) == []


def test_giro_de_las_lineas():
    assert rescue._giro({"dir": (1.0, 0.0)}) == 0
    assert rescue._giro({"dir": (0.0, -1.0)}) == 90 and rescue._giro({"dir": (0.0, 1.0)}) == 270
    assert rescue._giro({"dir": (0.7071, -0.7071)}) is None  # en diagonal: no se toca
