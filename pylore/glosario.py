"""Glosario opcional `glosario.csv` con formato `término_original;traducción[;idioma]`.

La tercera columna es el idioma de destino al que se aplica el término (por defecto `es`, así los
glosarios antiguos de dos columnas siguen valiendo). Al traducir solo se usan los términos cuyo
idioma coincide con el de destino (se compara el idioma base: `pt` vale para `pt-BR` y `pt-PT`).
"""

from __future__ import annotations

import csv
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import idiomas, rutas

log = logging.getLogger("pylore.glosario")

_CABECERAS = {"término_original", "termino_original", "original", "source", "term", "término"}


@dataclass(frozen=True)
class EntradaGlosario:
    original: str
    traduccion: str
    idioma: str = idiomas.DESTINO_POR_DEFECTO


def cargar_glosario(rutas_csv: Iterable[Path]) -> list[EntradaGlosario]:
    """Lee y fusiona glosarios; los posteriores tienen prioridad. Ignora comentarios y vacíos."""
    fusion: dict[tuple[str, str], EntradaGlosario] = {}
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
                idioma = (fila[2].strip() if len(fila) > 2 else "") or idiomas.DESTINO_POR_DEFECTO
                if num == 1 and original.lower() in _CABECERAS:
                    continue
                if traduccion:
                    fusion[(original.lower(), idiomas.base(idioma))] = EntradaGlosario(original, traduccion, idioma)
    return list(fusion.values())


def guardar_glosario(ruta: Path, entradas: list[EntradaGlosario]) -> Path:
    """Escribe el glosario (UTF-8, `original;traducción;idioma`) de forma atómica."""
    lineas = ["# Glosario de PyLore: término_original;traducción;idioma de destino (las líneas con # se ignoran)"]
    lineas += [f"{e.original};{e.traduccion};{e.idioma}" for e in entradas]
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


def para_destino(entradas: list[EntradaGlosario], lang_out: str) -> list[EntradaGlosario]:
    return [e for e in entradas if idiomas.mismo_idioma(e.idioma, lang_out)]


def a_glosario_babeldoc(entradas: list[EntradaGlosario], lang_out: str = idiomas.DESTINO_POR_DEFECTO, nombre: str = "glosario"):
    """Convierte al formato de BabelDOC (que solo envía al modelo los términos presentes en cada
    lote), con los términos del idioma de destino."""
    utiles = para_destino(entradas, lang_out)
    if not utiles:
        return None
    from babeldoc.glossary import Glossary, GlossaryEntry

    return Glossary(nombre, [GlossaryEntry(e.original, e.traduccion, lang_out) for e in utiles])
