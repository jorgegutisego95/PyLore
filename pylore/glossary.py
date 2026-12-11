"""Glosario opcional `glossary.csv` con formato `término_original;traducción[;idioma]`.

La tercera columna es el idioma de destino al que se aplica el término (por defecto `es`, así los
glosarios antiguos de dos columnas siguen valiendo). Al traducir solo se usan los términos cuyo
idioma coincide con el de destino (se compara el idioma base: `pt` vale para `pt-BR` y `pt-PT`).
"""

from __future__ import annotations

import csv
import json
import logging
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import i18n, system

log = logging.getLogger(__name__)

_CABECERAS = {"término_original", "termino_original", "original", "source", "term", "término"}


@dataclass(frozen=True)
class EntradaGlosario:
    original: str
    traduccion: str
    idioma: str = i18n.DESTINO_POR_DEFECTO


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
                idioma = (fila[2].strip() if len(fila) > 2 else "") or i18n.DESTINO_POR_DEFECTO
                if num == 1 and original.lower() in _CABECERAS:
                    continue
                if traduccion:
                    fusion[(original.lower(), i18n.base(idioma))] = EntradaGlosario(original, traduccion, idioma)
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
    la interfaz) y el de la carpeta del PDF (`glossary.csv` o, con el nombre antiguo, `glosario.csv`)."""
    if personalizado is not None:
        return [personalizado]
    junto_al_pdf = pdf.parent / system.NOMBRE_GLOSARIO
    if not junto_al_pdf.is_file() and (pdf.parent / "glosario.csv").is_file():
        junto_al_pdf = pdf.parent / "glosario.csv"
    candidatos = [system.carpeta_app() / system.NOMBRE_GLOSARIO, system.ruta_glosario_usuario(), junto_al_pdf]
    unicos: list[Path] = []
    for c in candidatos:
        if c.resolve() not in {u.resolve() for u in unicos}:
            unicos.append(c)
    return unicos


def para_destino(entradas: list[EntradaGlosario], lang_out: str) -> list[EntradaGlosario]:
    return [e for e in entradas if i18n.mismo_idioma(e.idioma, lang_out)]


def a_glosario_babeldoc(entradas: list[EntradaGlosario], lang_out: str = i18n.DESTINO_POR_DEFECTO, nombre: str = "glosario"):
    """Convierte al formato de BabelDOC (que solo envía al modelo los términos presentes en cada
    lote), con los términos del idioma de destino."""
    utiles = para_destino(entradas, lang_out)
    if not utiles:
        return None
    from babeldoc.glossary import Glossary, GlossaryEntry

    return Glossary(nombre, [GlossaryEntry(e.original, e.traduccion, lang_out) for e in utiles])


# --- Términos del manual (sugerencias para el glosario, sin gastar cuota) ---------------------
_PALABRA = r"[A-ZÀ-ÖØ-Þ][a-zß-öø-ÿ'’]+(?:[A-ZÀ-ÖØ-Þ][a-zß-öø-ÿ'’]+)?(?:-[A-Za-zÀ-ÿ'’]+)*"  # también «McAusland»
_RE_NOMBRE = re.compile(rf"(?<![\w'’-]){_PALABRA}(?:\s+(?:(?:of|the|de|del|la|el|von|van)\s+){{0,2}}{_PALABRA}){{0,3}}")
# Palabras que empiezan con mayúscula por estar al principio de una frase o ser de uso general.
_COMUNES = {
    "the", "a", "an", "this", "these", "that", "those", "in", "on", "at", "as", "if", "when", "but", "and", "or",
    "it", "its", "each", "all", "any", "some", "for", "from", "with", "by", "to", "of", "his", "her", "their",
    "they", "he", "she", "we", "you", "your", "our", "there", "here", "what", "which", "who", "how", "why", "while",
    "after", "before", "once", "then", "also", "however", "although", "because", "since", "so", "no", "not",
    "page", "table", "chapter", "figure", "appendix", "note", "example", "see", "one", "two", "three", "four",
    "five", "six", "seven", "eight", "nine", "ten", "first", "second", "third", "level", "roll", "result",
}


# Marca de agua de las tiendas de PDF con el nombre del comprador («Ana Pérez (Order #123456)»):
# es un dato personal y no un término del manual.
_RE_MARCA_TIENDA = re.compile(r"[^\n]{0,80}\((?:Order|Pedido)\s*#\s*\d+\)", re.IGNORECASE)
_LEGALES = {"license", "licence", "licensed", "copyright", "trademark", "trademarks", "ogl", "inc", "ltd", "llc",
            "writer", "writers", "editor", "editors", "contributor", "contributors", "artist", "artists", "layout",
            "publisher", "playtesters", "proofreader", "cartographer", "illustrator"}  # créditos y avisos legales
_LEGALES_FRASES = {"open game content", "product identity", "open game license", "all rights reserved"}


def _es_texto_legal(termino: str) -> bool:
    bajo = termino.lower()
    return bajo in _LEGALES_FRASES or any(p in _LEGALES for p in bajo.split())


def sugerir_terminos(pdf: Path, paginas: list[int] | None = None, conocidos: Iterable[str] = (), maximo: int = 80) -> list[dict]:
    """Nombres propios que se repiten en el PDF (lugares, dioses, facciones…), para fijar su
    traducción en el glosario y que todo el manual los trate igual. Se hace en local: no gasta cuota.

    Un término cuenta si aparece al menos 3 veces (2 de ellas en mitad de una frase, para no
    confundirlo con la primera palabra de una oración) y casi nunca en minúsculas."""
    import pymupdf

    textos = []
    with pymupdf.open(pdf) as doc:
        for n in (paginas or range(1, doc.page_count + 1))[:400]:
            textos.append(_RE_MARCA_TIENDA.sub(" ", doc[n - 1].get_text()))
    texto = re.sub(r"-\n(?=[a-z])", "", "\n".join(textos))
    texto = re.sub(r"\s+", " ", texto)
    total: Counter[str] = Counter()
    en_medio: Counter[str] = Counter()
    estadistica: Counter[str] = Counter()
    contexto: dict[str, str] = {}
    corrientes = set(re.findall(r"(?<![\w'’-])[a-zß-öø-ÿ]+", texto))  # palabras que se usan en minúscula
    for m in _RE_NOMBRE.finditer(texto):
        previo = texto[max(0, m.start() - 2):m.start()].strip()
        al_inicio = not previo or previo[-1] in ".!?:\"“”«»(—–•"
        palabras = m.group(0).split()
        n_palabras = len(palabras)
        while palabras and palabras[0].lower() in _COMUNES:  # «The Rat God» → «Rat God»
            palabras.pop(0)
        while palabras and palabras[-1].lower() in _COMUNES:  # «General The» → «General»
            palabras.pop()
        if al_inicio and len(palabras) > 1 and palabras[0].lower() in corrientes:
            palabras.pop(0)  # «Later Fafhrd»: «Later» solo va en mayúscula por abrir la frase
            while palabras and palabras[0].lower() in _COMUNES:  # «Gods of Lankhmar» → no «of Lankhmar»
                palabras.pop(0)
        if len(palabras) < n_palabras and palabras and m.group(0).split()[0] != palabras[0]:
            al_inicio = False  # lo que abría la frase era la palabra quitada, no el nombre
        if palabras:
            palabras[-1] = re.sub(r"['’]s?$", "", palabras[-1])  # «Leiber’s» cuenta como «Leiber»
        termino = " ".join(palabras)
        if len(termino) < 3 or termino.lower() in _COMUNES:
            continue
        total[termino] += 1
        siguiente = texto[m.end():m.end() + 3].lstrip()[:1]
        if (siguiente and (siguiente.isdigit() or siguiente in "+-−–")) or previo.endswith(";"):
            estadistica[termino] += 1  # «Fort +1», «; Atk claw…»: abreviaturas de una ficha de estadísticas
        if not al_inicio:
            en_medio[termino] += 1
        contexto.setdefault(termino, texto[max(0, m.start() - 60):m.end() + 60].strip())
    vistos = {c.strip().lower() for c in conocidos}
    salida = []
    for termino, veces in total.most_common():
        if veces < 3 or en_medio[termino] < 2 or termino.lower() in vistos:
            continue
        if estadistica[termino] >= veces * 0.4 or _es_texto_legal(termino):
            continue
        minusculas = len(re.findall(rf"(?<![\w-]){re.escape(termino.lower())}(?![\w-])", texto))
        if minusculas > veces * 0.3:
            continue  # palabra corriente («Law» / «law»)
        salida.append({"original": termino, "veces": veces, "contexto": contexto[termino]})
        if len(salida) >= maximo:
            break
    return salida


# ─── Propuesta de traducción para los términos sugeridos ───────────────────────────────────────
def clasificar_terminos(terminos: list[dict], texto_original: str, texto_traducido: str) -> None:
    """Marca cada término sugerido según cómo quedó en la traducción ya hecha (sin gastar cuota):
    «igual» si sigue apareciendo tal cual (un nombre propio: «Lankhmar»), «traducir» si no («Fate» ya
    no aparece porque se tradujo por «Destino») y «sin_datos» si no hay traducción con la que comparar.
    Antes todos se proponían sin traducir, también «Fate» o «Strength»."""
    for t in terminos:
        if not texto_traducido.strip():
            t["tipo"] = "sin_datos"
            continue
        patron = rf"(?<![\w-]){re.escape(t['original'])}(?![\w-])"
        en_original = len(re.findall(patron, texto_original)) or 1
        en_traduccion = len(re.findall(patron, texto_traducido))
        t["tipo"] = "igual" if en_traduccion >= en_original * 0.5 else "traducir"


def prompt_terminos(terminos: list[dict], nombre_destino: str) -> str:
    entradas = [{"id": str(i), "input": t["original"], "context": t.get("contexto", "")[:160]} for i, t in enumerate(terminos)]
    return (
        f"These terms recur in a tabletop role-playing book (places, gods, factions, game attributes, rules). "
        f"For each item give the translation into {nombre_destino} that should be used consistently through the whole "
        "book, following all the rules above: translate game terms and common words; keep proper names unchanged "
        "when they are not normally translated. Use the context only to understand the term. "
        'Return only a JSON array: [{"id": "...", "output": "..."}, ...], one item per input, same ids.\n\n'
        + json.dumps(entradas, ensure_ascii=False)
    )


def leer_propuestas(respuesta: str, total: int) -> dict[int, str]:
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        return {}
    salida = {}
    for d in datos if isinstance(datos, list) else []:
        if isinstance(d, dict) and isinstance(d.get("output"), str) and d["output"].strip() and str(d.get("id", "")).isdigit():
            if 0 <= int(d["id"]) < total:
                salida[int(d["id"])] = d["output"].strip()
    return salida


def proponer_traducciones(terminos: list[dict], lang_in: str, lang_out: str) -> dict[int, str]:
    """Una petición al modelo (con la cadena de respaldo y el contador de consumo de siempre) con la
    traducción propuesta de cada término. Sin ningún proveedor con clave, no propone nada."""
    from . import config, i18n
    from . import prompt as prompt_mod
    from .engine.llm import TraductorRolLLM
    from .engine.pipeline import crear_cadena_clientes

    ajustes = config.cargar_ajustes()
    clientes = crear_cadena_clientes(ajustes)
    if not clientes or not terminos:
        return {}
    lang_in = lang_in if lang_in not in ("", "auto") else "en"
    traductor = TraductorRolLLM(clientes, prompt_mod.construir_prompt_sistema(lang_in, lang_out), lang_in=lang_in,
                                lang_out=lang_out, rpm=ajustes.peticiones_por_minuto)
    respuesta = traductor.traducir_aparte(prompt_terminos(terminos, i18n.destino(lang_out).nombre_en))
    return leer_propuestas(respuesta, len(terminos))
