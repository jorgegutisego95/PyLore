"""Glosario opcional `glosario.csv` con formato `término_original;traducción`."""

from __future__ import annotations

import csv
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import rutas

log = logging.getLogger("pylore.glosario")

_CABECERAS = {"término_original", "termino_original", "original", "source", "term", "término"}


@dataclass(frozen=True)
class EntradaGlosario:
    original: str
    traduccion: str


def cargar_glosario(rutas_csv: Iterable[Path]) -> list[EntradaGlosario]:
    """Lee y fusiona glosarios; los posteriores tienen prioridad. Ignora comentarios y vacíos."""
    fusion: dict[str, EntradaGlosario] = {}
    for ruta in rutas_csv:
        if not ruta.is_file():
            continue
        log.info("Cargando glosario: %s", ruta)
        with ruta.open("r", encoding="utf-8-sig", newline="") as fh:
            for num, fila in enumerate(csv.reader(fh, delimiter=";"), start=1):
                if not fila or not fila[0].strip() or fila[0].lstrip().startswith("#"):
                    continue
                if len(fila) < 2:
                    log.warning("%s, línea %d ignorada (se esperaba «original;traducción»).", ruta.name, num)
                    continue
                original, traduccion = fila[0].strip(), fila[1].strip()
                if num == 1 and original.lower() in _CABECERAS:
                    continue
                if traduccion:
                    fusion[original.lower()] = EntradaGlosario(original, traduccion)
    return list(fusion.values())


def guardar_glosario(ruta: Path, entradas: list[EntradaGlosario]) -> Path:
    """Escribe el glosario (UTF-8, `original;traducción`) de forma atómica."""
    lineas = ["# Glosario de PyLore: término_original;traducción (las líneas con # se ignoran)"]
    lineas += [f"{e.original};{e.traduccion}" for e in entradas]
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    temporal.replace(ruta)
    return ruta


def rutas_glosario_para(pdf: Path, personalizado: Path | None = None) -> list[Path]:
    """Orden de búsqueda (los posteriores mandan): glosario de la app, el del usuario (editable en
    la interfaz) y el de la carpeta del PDF."""
    if personalizado is not None:
        return [personalizado]
    candidatos = [rutas.carpeta_app() / rutas.NOMBRE_GLOSARIO, rutas.ruta_glosario_usuario(), pdf.parent / rutas.NOMBRE_GLOSARIO]
    unicos: list[Path] = []
    for c in candidatos:
        if c.resolve() not in {u.resolve() for u in unicos}:
            unicos.append(c)
    return unicos


def a_glosario_babeldoc(entradas: list[EntradaGlosario], nombre: str = "glosario"):
    """Convierte al formato de BabelDOC, que solo envía al modelo los términos presentes en cada lote."""
    if not entradas:
        return None
    from babeldoc.glossary import Glossary, GlossaryEntry

    return Glossary(nombre, [GlossaryEntry(e.original, e.traduccion, "es") for e in entradas])
