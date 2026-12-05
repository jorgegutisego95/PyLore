"""Composición de PDF a partir de los tramos traducidos.

- `componer_mono`: el documento completo con la numeración original; las páginas ya traducidas
  se sustituyen por su traducción y el resto queda como en el original. Se usa para el PDF parcial
  de la vista previa y para el resultado final. Conserva el índice (marcadores) del original.
- `concatenar`: une los PDF bilingües de los tramos en orden.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pymupdf

log = logging.getLogger("pylore.motor.composicion")


def _guardar(doc: pymupdf.Document, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    doc.save(temporal, garbage=3, deflate=True)
    temporal.replace(destino)


def componer_mono(original: Path, traducidas: dict[int, tuple[Path, int]], destino: Path) -> None:
    """`traducidas`: página original (base 1) → (PDF del tramo, índice de página en ese PDF, base 0)."""
    abiertos: dict[Path, pymupdf.Document] = {}
    try:
        with pymupdf.open(original) as orig:
            nuevo = pymupdf.open()
            total = orig.page_count
            n = 1
            while n <= total:
                if n in traducidas:
                    fuente, indice = traducidas[n]
                    doc = abiertos.get(fuente) or abiertos.setdefault(fuente, pymupdf.open(fuente))
                    # Agrupa páginas consecutivas del mismo tramo en una sola inserción.
                    fin = n
                    while fin + 1 <= total and fin + 1 in traducidas and traducidas[fin + 1][0] == fuente and traducidas[fin + 1][1] == indice + (fin + 1 - n):
                        fin += 1
                    nuevo.insert_pdf(doc, from_page=indice, to_page=indice + (fin - n))
                else:
                    fin = n
                    while fin + 1 <= total and fin + 1 not in traducidas:
                        fin += 1
                    nuevo.insert_pdf(orig, from_page=n - 1, to_page=fin - 1)
                n = fin + 1
            try:
                toc = orig.get_toc(simple=False)
                if toc:
                    nuevo.set_toc(toc)
            except Exception as exc:  # noqa: BLE001 - un índice raro no debe impedir el resultado
                log.warning("No se pudo copiar el índice del PDF: %s", exc)
            _guardar(nuevo, destino)
            nuevo.close()
    finally:
        for d in abiertos.values():
            d.close()


def concatenar(pdfs: list[Path], destino: Path) -> None:
    nuevo = pymupdf.open()
    for ruta in pdfs:
        with pymupdf.open(ruta) as d:
            nuevo.insert_pdf(d)
    _guardar(nuevo, destino)
    nuevo.close()


def dividir_en_tramos(paginas: list[int], tamano: int) -> list[list[int]]:
    if tamano <= 0 or len(paginas) <= tamano:
        return [list(paginas)]
    return [paginas[i : i + tamano] for i in range(0, len(paginas), tamano)]
