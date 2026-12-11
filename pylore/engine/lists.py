"""Listas numeradas que BabelDOC funde en un solo párrafo.

En el original, «1: Cristal ahumado…», «2: Mármol liso…» van cada una en su línea; BabelDOC las junta
en un párrafo («1: Cristal… 2: Mármol… 3: …»). Después de traducir, PyLore busca esos párrafos, comprueba
en la página original que los números empezaban línea y los vuelve a escribir como lista, uno por
línea y con sangría francesa, en el mismo sitio (aprovechando el hueco de debajo y, si hace falta,
reduciendo un poco la letra). Si no caben, el párrafo se queda como estaba.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pymupdf

from . import layout

log = logging.getLogger(__name__)

MINIMO_ELEMENTOS = 3
REDUCCION = 0.8
# «1:», «2.», «3)» al principio de una línea del original.
_RE_INICIO = re.compile(r"^\s*(\d{1,2})\s*[:.)](?=\s)")
# El mismo número dentro del párrafo traducido: al principio o tras un espacio, una etiqueta o el
# final de la frase anterior («…DC 10).2: Mármol»), y seguido de un espacio o de una etiqueta («<b>2:</b>»).
_RE_MARCA = re.compile(r"(?:^|(?<=[\s>.;,)\]]))(\d{1,2})\s*[:.)](?=\s|<)")
_RE_ETIQUETA = re.compile(r"</?([ib]|sup)>")


def numeros_de_linea(pagina: pymupdf.Page) -> set[int]:
    """Números con los que empieza alguna línea de la página («1:», «2.»…)."""
    numeros = set()
    for bloque in layout._lineas(pagina):
        for ln in bloque:
            m = _RE_INICIO.match(layout._texto(ln))
            if m:
                numeros.add(int(m.group(1)))
    return numeros


def _equilibrar(trozos: list[str]) -> list[str]:
    """Cada elemento con sus <i>/<b> cerrados (una cursiva puede empezar en un elemento y acabar en otro)."""
    salida, abiertas = [], []
    for trozo in trozos:
        texto = "".join(f"<{e}>" for e in abiertas) + trozo
        for m in _RE_ETIQUETA.finditer(trozo):
            nombre = m.group(1)
            if m.group(0).startswith("</"):
                if nombre in abiertas:
                    abiertas.remove(nombre)
            else:
                abiertas.append(nombre)
        salida.append(texto + "".join(f"</{e}>" for e in reversed(abiertas)))
    return salida


def elementos(html_texto: str, numeros_originales: set[int]) -> list[str] | None:
    """El párrafo partido en elementos si es una lista fundida: empieza por un número, los números
    siguen uno tras otro y en el original empezaban línea. None si no lo es."""
    plano = re.sub(r"<[^>]+>", "", html_texto).lstrip()
    if not _RE_INICIO.match(plano):
        return None
    marcas, esperado = [], None
    for m in _RE_MARCA.finditer(html_texto):
        n = int(m.group(1))
        if esperado is None or n == esperado:
            if n not in numeros_originales:
                return None
            inicio = m.start()
            while (abre := re.search(r"<(?:[ib]|sup)>$", html_texto[:inicio])):  # «<b>2:</b>»: el corte va antes de <b>
                inicio = abre.start()
            marcas.append(inicio)
            esperado = n + 1
    if len(marcas) < MINIMO_ELEMENTOS:
        return None
    # La primera marca va al principio (quizá tras una etiqueta de apertura).
    if re.sub(r"<[^>]+>", "", html_texto[: marcas[0]]).strip():
        return None
    trozos = [html_texto[a:b].strip() for a, b in zip(marcas, [*marcas[1:], len(html_texto)], strict=True)]
    trozos[0] = html_texto[: marcas[0]] + trozos[0]
    return _equilibrar(trozos)


def html_lista(items: list[str], tamano: float, color: int, css_fuentes: str) -> str:
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    familia = "pylore, serif" if css_fuentes else "serif"
    estilo = (f"font-family: {familia}; font-size: {tamano:.2f}px; text-align: left; line-height: 1.2; "
              f"margin: 0 0 {tamano * 0.25:.2f}px 0; padding-left: 1.4em; text-indent: -1.4em; color: rgb({r},{g},{b});")
    return (f"<style>body {{ margin: 0; padding: 0; }} {css_fuentes}</style>"
            + "".join(f'<p style="{estilo}">{x}</p>' for x in items))


def separar_pagina(pagina: pymupdf.Page, original: pymupdf.Page) -> int:
    """Separa las listas fundidas de `pagina` (traducida) mirando `original`. Devuelve cuántas."""
    from .. import corrections

    numeros = numeros_de_linea(original)
    if len(numeros) < MINIMO_ELEMENTOS:
        return 0
    planes = []
    for lineas in corrections._parrafos(pagina):
        if any(abs(ln["dir"][1]) > 0.01 for ln in lineas):
            continue
        items = elementos(layout._html_parrafo(lineas, set()), numeros)
        al_principio = sum(1 for ln in lineas if _RE_INICIO.match(layout._texto(ln)))
        if items and al_principio < len(items):  # si cada número ya empieza línea, ya está separada
            planes.append((corrections._caja(lineas), items))
    hechas = 0
    for caja, items in planes:
        def componer(t, color, css, _alineacion, items=items):
            return html_lista(items, t, color, css)
        try:
            corrections.corregir_pagina(pagina, caja, "", componer=componer, reduccion=REDUCCION)
            hechas += 1
        except (corrections.TextoNoCabe, ValueError) as exc:
            log.info("Lista de la página %d sin separar: %s", pagina.number + 1, exc)
    return hechas


def separar(mono: Path, original: Path, paginas: list[int]) -> int:
    """Separa las listas fundidas del PDF `mono`, cuya página i es la `paginas[i]` (base 1) del
    `original`. Devuelve cuántas listas ha separado."""
    total = 0
    with pymupdf.open(mono) as doc, pymupdf.open(original) as orig:
        for i, n in enumerate(paginas):
            if i < doc.page_count and 1 <= n <= orig.page_count:
                total += separar_pagina(doc[i], orig[n - 1])
        if total:
            temporal = mono.with_name(mono.name + ".lists.tmp")
            doc.save(temporal, garbage=3, deflate=True)
    if total:
        temporal.replace(mono)
        log.info("Listas numeradas separadas: %d.", total)
    return total
