"""Genera el PDF de regresión `tests/regression/sample.pdf`.

Contiene, en 2 páginas, los casos que históricamente se quedaban sin traducir:
párrafos normales, cursivas (fuente «Times-Italic», que pdf2zh 1.x confundía con
fórmulas), negritas, una tabla con bordes y notación de dados (1d20, 2d6+3).

Usa solo fuentes base-14 de PDF, así que funciona igual en Windows y Linux.
Ejecutar:  python tests/regression/make_sample.py
"""

from __future__ import annotations

from pathlib import Path

import fitz  # PyMuPDF

SALIDA = Path(__file__).resolve().parent / "regresion_rol.pdf"

NORMAL = "tiro"  # Times-Roman
CURSIVA = "tiit"  # Times-Italic
NEGRITA = "tibo"  # Times-Bold

# Frases con marcas reconocibles: el test comprueba que NO sobreviven en inglés.
PARRAFO_NORMAL = (
    "The heroes enter the flooded crypt at dusk. Each character must make a "
    "Reflex save (DC 12) or slip on the wet stones and take 1d6 damage. "
    "The ancient guardian wakes when the first torch is lit."
)
PARRAFO_CURSIVO = (
    "Read aloud: The air smells of salt and old bones. Somewhere below, a bell "
    "rings three times, although no one has climbed the tower for a hundred years."
)
PARRAFO_NEGRITA = (
    "Judge: If the party is stealthy, the guardian attacks with a -2 penalty "
    "to its first attack roll."
)
LINEA_STATS = (
    "Init +1; Atk saber +3 melee (1d8+3); AC 12; HD 2d8+4 (10 hp); MV 30'; "
    "Act 1d20; SV Fort +2, Ref +1, Will -1."
)

TABLA = [
    ("Roll 1d20", "Weather", "Effect"),
    ("1-5", "Sunny and clear", "No penalty to ranged attacks."),
    ("6-12", "Light drizzle", "Ranged attacks take a -1 penalty."),
    ("13-18", "Heavy storm", "Ranged attacks take a -4 penalty; roll 2d6+3 for wind."),
    ("19-20", "Hurricane", "Everyone must tie themselves down and hope for the best."),
]


def _caja(page: fitz.Page, rect: fitz.Rect, texto: str, fuente: str, tam: float) -> None:
    sobra = page.insert_textbox(rect, texto, fontname=fuente, fontsize=tam, align=0)
    if sobra < 0:
        raise RuntimeError(f"El texto no cabe en {rect}: {texto[:40]}…")


def generar(destino: Path = SALIDA) -> Path:
    doc = fitz.open()

    # Página 1: párrafos.
    p1 = doc.new_page(width=595, height=842)  # A4
    _caja(p1, fitz.Rect(60, 55, 535, 100), "Chapter 1: The Drowned Crypt", NEGRITA, 18)
    _caja(p1, fitz.Rect(60, 110, 535, 190), PARRAFO_NORMAL, NORMAL, 12)
    _caja(p1, fitz.Rect(60, 200, 535, 260), PARRAFO_CURSIVO, CURSIVA, 12)
    _caja(p1, fitz.Rect(60, 270, 535, 320), PARRAFO_NEGRITA, NEGRITA, 12)
    _caja(p1, fitz.Rect(60, 330, 535, 380), LINEA_STATS, CURSIVA, 11)
    _caja(
        p1,
        fitz.Rect(60, 390, 535, 470),
        "The guardian carries a rusty key. Whoever takes the key hears whispers "
        "every night until the bell is silenced forever.",
        NORMAL,
        12,
    )

    # Página 2: tabla con bordes.
    p2 = doc.new_page(width=595, height=842)
    _caja(p2, fitz.Rect(60, 55, 535, 100), "Weather Table", NEGRITA, 16)
    _caja(
        p2,
        fitz.Rect(60, 100, 535, 135),
        "Roll on this table at the start of each day at sea.",
        CURSIVA,
        12,
    )
    col_x = [60, 150, 290, 535]
    fila_h = 52
    y0 = 140
    for i, fila in enumerate(TABLA):
        y = y0 + i * fila_h
        for j, celda in enumerate(fila):
            rect = fitz.Rect(col_x[j] + 4, y + 4, col_x[j + 1] - 4, y + fila_h - 2)
            _caja(p2, rect, celda, NEGRITA if i == 0 else NORMAL, 11)
    y_fin = y0 + len(TABLA) * fila_h
    for i in range(len(TABLA) + 1):
        p2.draw_line((col_x[0], y0 + i * fila_h), (col_x[-1], y0 + i * fila_h), width=0.8)
    for x in col_x:
        p2.draw_line((x, y0), (x, y_fin), width=0.8)
    _caja(
        p2,
        fitz.Rect(60, y_fin + 20, 535, y_fin + 80),
        "After the storm passes, the crew may repair the ship with a successful "
        "Intelligence check (1d20 + Int modifier).",
        NORMAL,
        12,
    )

    destino.parent.mkdir(parents=True, exist_ok=True)
    doc.save(destino, garbage=3, deflate=True)
    doc.close()
    return destino


if __name__ == "__main__":
    print(f"PDF de regresión generado en: {generar()}")
