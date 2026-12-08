"""Verificación de completitud de una traducción.

Por cada página comprobada:
- número de páginas original vs traducido;
- longitud de texto (detecta páginas vacías o posibles truncamientos);
- **texto sin traducir**: proporción de secuencias de 4 palabras del original que reaparecen
  idénticas en la traducción (independiente del idioma) + frecuencia de palabras típicas del
  idioma de origen;
- marcadores internos sin resolver ({v1}, <style id='1'>, <b1>…).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from . import idiomas, pdfutil
from .textos import N_, tr

RE_MARCADORES = re.compile(r"\{\s*v\s*\d+\s*\}|<\s*/?\s*style[^>]*>|</?b\d+>")
RE_GUION_FINAL = re.compile(r"(\w)[-­]\s*\n\s*(\w)")

UMBRAL_SIN_TRADUCIR = 0.10  # >10 % de secuencias del original intactas
UMBRAL_TRUNCADO = 0.60  # el español suele ocupar igual o más que el inglés
MIN_CHARS_PAGINA = 80


@dataclass
class MetricaPagina:
    pagina: int
    caracteres_original: int
    caracteres_traducido: int
    proporcion: float
    sin_traducir: float  # 0..1
    marcadores_sueltos: int
    motivos: list[str] = field(default_factory=list)
    muestras_sin_traducir: list[str] = field(default_factory=list)

    @property
    def sospechosa(self) -> bool:
        return bool(self.motivos)


@dataclass
class InformeVerificacion:
    paginas_original: int
    paginas_traducido: int
    paginas_comprobadas: int
    caracteres_original: int
    caracteres_traducido: int
    proporcion_global: float
    sin_traducir_global: float
    paginas: list[MetricaPagina]
    avisos: list[str] = field(default_factory=list)

    @property
    def sospechosas(self) -> list[MetricaPagina]:
        return [p for p in self.paginas if p.sospechosa]

    @property
    def estado(self) -> str:
        if self.paginas_original != self.paginas_traducido:
            return "error"
        return "avisos" if (self.sospechosas or self.avisos) else "ok"

    def como_dict(self) -> dict:
        datos = asdict(self)
        datos["estado"] = self.estado
        datos["sospechosas"] = [p.pagina for p in self.sospechosas]
        for p, m in zip(datos["paginas"], self.paginas):
            p["sospechosa"] = m.sospechosa
        return datos


def _normalizar(texto: str) -> str:
    return RE_GUION_FINAL.sub(r"\1\2", texto)


def _ngramas(ps: list[str], n: int = 4) -> set[tuple[str, ...]]:
    return {tuple(ps[i : i + n]) for i in range(len(ps) - n + 1)}


def _muestras(texto_original: str, gramas_comunes: set[tuple[str, ...]], maximo: int = 3, minimo: int = 5) -> list[str]:
    """Fragmentos del original (≥ `minimo` palabras seguidas) que reaparecen intactos en la traducción."""
    texto = _normalizar(texto_original)
    coincidencias = list(pdfutil._RE_PALABRA.finditer(texto))
    ps = [m.group(0).lower() for m in coincidencias]
    intacta = [False] * len(ps)
    for i in range(len(ps) - 3):
        if tuple(ps[i : i + 4]) in gramas_comunes:
            for j in range(i, i + 4):
                intacta[j] = True
    tramos: list[tuple[int, int]] = []
    i = 0
    while i < len(ps):
        if intacta[i]:
            j = i
            while j + 1 < len(ps) and intacta[j + 1]:
                j += 1
            if j - i + 1 >= minimo:
                tramos.append((i, j))
            i = j + 1
        else:
            i += 1
    tramos.sort(key=lambda t: t[1] - t[0], reverse=True)
    salida = []
    for a, b in tramos[:maximo]:
        fragmento = " ".join(texto[coincidencias[a].start() : coincidencias[b].end()].split())
        salida.append(fragmento[:160])
    return salida


def _parece_frase(fragmento: str, lang_in: str) -> bool:
    """Distingue una frase real sin traducir de líneas de estadísticas o abreviaturas (AC 12; HD 2d8…)."""
    ps = pdfutil.palabras(fragmento)
    largas = [p for p in ps if len(p) >= 3]
    vocab = pdfutil.PALABRAS_FRECUENTES.get(lang_in)
    if vocab:
        return len(ps) >= 5 and sum(p in vocab for p in ps) >= 2
    return len(largas) >= 6


def _es_cjk(lang_out: str) -> bool:
    try:
        return idiomas.destino(lang_out).cjk
    except ValueError:
        return idiomas.base(lang_out) in ("zh", "ja", "ko")


def analizar_pagina(
    numero: int, texto_original: str, texto_traducido: str, lang_in: str = "en", lang_out: str = idiomas.DESTINO_POR_DEFECTO
) -> MetricaPagina:
    original = _normalizar(texto_original).strip()
    traducido = _normalizar(texto_traducido).strip()
    co, ct = len(original), len(traducido)
    proporcion = ct / co if co else (1.0 if ct == 0 else 2.0)

    g_orig = _ngramas(pdfutil.palabras(original))
    g_trad = _ngramas(pdfutil.palabras(traducido))
    comunes = g_orig & g_trad
    sin_traducir = len(comunes) / len(g_orig) if g_orig else 0.0
    marcadores = len(RE_MARCADORES.findall(traducido))

    muestras = _muestras(original, comunes) if comunes else []
    motivos: list[str] = []
    if co >= MIN_CHARS_PAGINA and ct == 0:
        motivos.append(N_("La página traducida está vacía aunque el original tiene texto."))
    elif co >= 200 and proporcion < UMBRAL_TRUNCADO and not _es_cjk(lang_out):  # en chino/japonés/coreano ocupa menos
        motivos.append(tr("Posible truncamiento: el texto traducido ocupa el {p} del original.", p=f"{proporcion:.0%}"))
    if len(comunes) >= 3 and sin_traducir >= UMBRAL_SIN_TRADUCIR:
        motivos.append(tr("Queda texto en el idioma original (≈{p} de la página).", p=f"{sin_traducir:.0%}"))
    elif any(_parece_frase(m, lang_in) for m in muestras):
        motivos.append(N_("Hay al menos una frase completa sin traducir."))
    else:
        vocab = pdfutil.PALABRAS_FRECUENTES.get(lang_in)
        ps = pdfutil.palabras(traducido)
        if vocab and not idiomas.mismo_idioma(lang_in, lang_out) and len(ps) >= 40:
            ratio = sum(p in vocab for p in ps) / len(ps)
            if ratio >= 0.10:
                motivos.append(tr("Muchas palabras típicas del idioma original ({p}).", p=f"{ratio:.0%}"))
    if marcadores:
        motivos.append(tr("{n} marcador(es) interno(s) sin resolver (p. ej. {{v1}}).", n=marcadores))

    return MetricaPagina(
        pagina=numero,
        caracteres_original=co,
        caracteres_traducido=ct,
        proporcion=round(proporcion, 3),
        sin_traducir=round(sin_traducir, 3),
        marcadores_sueltos=marcadores,
        motivos=motivos,
        muestras_sin_traducir=muestras,
    )


def verificar(
    pdf_original: Path, pdf_traducido: Path, paginas: list[int] | None = None, lang_in: str = "en",
    lang_out: str = idiomas.DESTINO_POR_DEFECTO,
) -> InformeVerificacion:
    with pymupdf.open(pdf_original) as d_orig, pymupdf.open(pdf_traducido) as d_trad:
        n_orig, n_trad = d_orig.page_count, d_trad.page_count
        objetivo = paginas or list(range(1, n_orig + 1))
        metricas: list[MetricaPagina] = []
        avisos: list[str] = []
        if n_orig != n_trad:
            avisos.append(tr("El número de páginas no coincide: original {o}, traducido {t}.", o=n_orig, t=n_trad))
        total_comunes = total_gramas = 0
        for n in objetivo:
            t_orig = d_orig[n - 1].get_text("text")
            if n > n_trad:
                metricas.append(
                    MetricaPagina(n, len(t_orig.strip()), 0, 0.0, 1.0, 0, [N_("Falta esta página en el PDF traducido.")])
                )
                continue
            m = analizar_pagina(n, t_orig, d_trad[n - 1].get_text("text"), lang_in, lang_out)
            metricas.append(m)
            g = len(_ngramas(pdfutil.palabras(_normalizar(t_orig))))
            total_gramas += g
            total_comunes += round(m.sin_traducir * g)

    co = sum(m.caracteres_original for m in metricas)
    ct = sum(m.caracteres_traducido for m in metricas)
    return InformeVerificacion(
        paginas_original=n_orig,
        paginas_traducido=n_trad,
        paginas_comprobadas=len(metricas),
        caracteres_original=co,
        caracteres_traducido=ct,
        proporcion_global=round(ct / co, 3) if co else 1.0,
        sin_traducir_global=round(total_comunes / total_gramas, 3) if total_gramas else 0.0,
        paginas=metricas,
        avisos=avisos,
    )
