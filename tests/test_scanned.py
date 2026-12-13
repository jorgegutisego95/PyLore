"""Páginas escaneadas: OCR propio, párrafos, traducción y página rehecha con su fondo (engine/scanned.py)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf

from pylore.engine import scanned
from pylore.engine.scanned import Linea, PaginaEscaneada, Parrafo

PROSA = [
    "The primary worshippers of Mordiggian are men and",
    "women who, through vile rituals and necrophagy, have",
    "transformed themselves into hideous flesh-eating mon-",
    "strosities. As such, these death cultists are not truly",
    "undead but rather a perverse parody of un-death.",
    "Yet their soulless nature and sluggish decline into",
    "un-death allows them to be turned by clerics.",
]


def _lineas(textos, x0=40.0, y0=100.0, alto=11.0, paso=13.0, ancho=260.0):
    return [Linea((x0, y0 + i * paso, x0 + ancho, y0 + i * paso + alto), t) for i, t in enumerate(textos)]


def test_pagina_de_texto_frente_a_mapa_o_portada():
    assert scanned.es_pagina_de_texto(_lineas(PROSA))
    assert not scanned.es_pagina_de_texto(_lineas(["CRYPT OF THE", "DEVIL LICH", "GOODMAN", "GAMES", "DCC RPG",
                                                   "A VICIOUS DCC RPG DUNGEON CRAWL"]))  # portada
    assert not scanned.es_pagina_de_texto(_lineas(["7 (or 7a)", "N", "Level 1", "HALLS OF SORROW", "-5 Feet", "S", "9"]))  # mapa
    assert not scanned.es_pagina_de_texto(_lineas(PROSA[:3]))  # muy poco texto


def test_parrafos_columnas_huecos_y_guiones():
    izquierda = _lineas(PROSA)
    derecha = _lineas(["Area 1-2 - Halls of Opulence: You tread a massive hall", "built of pure white marble."], x0=320)
    titulo = [Linea((360.0, 60.0, 520.0, 76.0), "DEATH CULT OF THE CORPSE GOD")]
    segundo = _lineas(["A second paragraph after a gap starts here", "and goes on."], y0=220)
    pars = scanned.parrafos(izquierda + segundo + derecha + titulo)
    textos = [p.texto for p in pars]
    assert textos[0].startswith("The primary worshippers") and "monstrosities." in textos[0]  # guion de partir unido
    assert "un-death allows" in textos[0]  # el guion de verdad se queda
    assert textos[1].startswith("A second paragraph")  # el hueco separa párrafos
    assert any(t.startswith("Area 1-2") for t in textos) and "DEATH CULT OF THE CORPSE GOD" in textos
    assert next(p for p in pars if p.texto.startswith("DEATH")).centrado
    assert not pars[0].centrado


def test_fin_de_parrafo_sin_hueco():
    """Una línea corta que acaba en punto cierra el párrafo aunque no haya hueco debajo."""
    lineas = _lineas(["First paragraph runs across the whole width of column", "and ends here."], ancho=260)
    lineas[1] = Linea((40.0, lineas[1].caja[1], 140.0, lineas[1].caja[3]), "and ends here.")
    lineas += _lineas(["Second paragraph starts right below with no gap at all"], y0=126)
    assert [p.texto[:6] for p in scanned.parrafos(lineas)] == ["First ", "Second"]


def test_prompt_lectura_y_guardado(tmp_path):
    paginas = [PaginaEscaneada(3, [Parrafo((1, 2, 3, 4), "Hello there.", 11.0, [(1, 2, 3, 4)])])]
    prompt = scanned.prompt_traduccion(paginas, "Spanish")
    assert json.loads(prompt.split("\n\n", 1)[1]) == [{"id": "3:0", "input": "Hello there."}]
    assert "OCR" in prompt
    respuesta = json.dumps([{"id": "3:0", "output": " Hola. "}, {"id": "9:9", "output": "x"}])
    assert scanned.leer_traducciones(respuesta, paginas) == {"3:0": "Hola."}
    assert scanned.leer_traducciones("roto", paginas) == {}
    scanned.guardar(paginas, tmp_path / "s.json")
    assert scanned.cargar(tmp_path / "s.json") == paginas
    assert scanned.cargar(tmp_path / "no.json") is None


def _escaneado(ruta: Path, fondo=(235, 225, 200)) -> Path:
    """PDF de una página que es solo una imagen: texto «impreso» sobre un fondo de color papel."""
    origen = pymupdf.open()
    p = origen.new_page(width=400, height=300)
    p.draw_rect(p.rect, color=None, fill=[c / 255 for c in fondo])
    for i, t in enumerate(PROSA):
        p.insert_text((40, 60 + i * 16), t, fontsize=11)
    pix = p.get_pixmap(dpi=144)
    doc = pymupdf.open()
    nueva = doc.new_page(width=400, height=300)
    nueva.insert_image(nueva.rect, pixmap=pix)
    doc.save(ruta)
    return ruta


class _OcrFalso:
    """Devuelve las líneas que sabemos que hay en `_escaneado` (en píxeles a ESCALA)."""

    def __call__(self, _png):
        e = scanned.ESCALA
        cajas = [[(40 * e, (50 + i * 16) * e), (300 * e, (50 + i * 16) * e), (300 * e, (63 + i * 16) * e), (40 * e, (63 + i * 16) * e)]
                 for i in range(len(PROSA))]
        return SimpleNamespace(boxes=cajas, txts=list(PROSA), scores=[0.95] * len(PROSA))


def test_de_principio_a_fin(tmp_path):
    original = _escaneado(tmp_path / "scan.pdf")
    assert scanned.candidatas(original, [1]) == [1]
    paginas = scanned.analizar(original, [1], _OcrFalso())
    assert len(paginas) == 1 and paginas[0].parrafos
    traducciones = {paginas[0].clave(i): "Los principales adoradores de Mordiggian son hombres y mujeres." for i in range(len(paginas[0].parrafos))}
    mono = tmp_path / "mono.pdf"
    mono.write_bytes(original.read_bytes())
    assert scanned.sustituir(mono, original, {1: 0}, paginas, traducciones) == 1
    pagina = pymupdf.open(mono)[0]
    assert "Los principales adoradores" in pagina.get_text()
    # Sin recuadros blancos: donde estaba el texto ahora está el fondo de papel.
    # Últimas líneas del original: la traducción (más corta) ya no llega ahí.
    pix = pagina.get_pixmap(dpi=72, clip=pymupdf.Rect(45, 140, 290, 160))
    muestras = [pix.pixel(x, y) for x in range(0, pix.width, 5) for y in range(pix.height)]
    claros = [m for m in muestras if sum(m) > 600]
    blancos_puros = [m for m in muestras if min(m) > 250]
    assert len(claros) > len(muestras) * 0.6 and len(blancos_puros) < len(muestras) * 0.2


def test_sin_traducciones_no_se_toca(tmp_path):
    original = _escaneado(tmp_path / "scan.pdf")
    paginas = scanned.analizar(original, [1], _OcrFalso())
    mono = tmp_path / "mono.pdf"
    mono.write_bytes(original.read_bytes())
    assert scanned.sustituir(mono, original, {1: 0}, paginas, {}) == 0
    assert pymupdf.open(mono)[0].get_text().strip() == ""
