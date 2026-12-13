"""Utilidades de PDF: rangos de páginas, validación y detección del idioma de origen.

Detección de PDFs escaneados y OCR local previo (RapidOCR, sin enviar imágenes a internet).

Verificación de completitud de una traducción.

Por cada página comprobada:
- número de páginas original vs traducido;
- longitud de texto (detecta páginas vacías o posibles truncamientos);
- **texto sin traducir**: proporción de secuencias de 4 palabras del original que reaparecen
  idénticas en la traducción (independiente del idioma) + frecuencia de palabras típicas del
  idioma de origen;
- marcadores internos sin resolver ({v1}, <style id='1'>, <b1>…).
"""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from . import i18n, system
from .i18n import N_, tr

log = logging.getLogger(__name__)


# ─── pdfutil ───────────────────────────────────────────────────────────────────────────────────

# Palabras muy frecuentes por idioma (para detectar el idioma de origen y texto sin traducir).
PALABRAS_FRECUENTES: dict[str, frozenset[str]] = {
    "en": frozenset(
        "the and of to is are with you your that this for from on or be it they their there will can "
        "if when which have has into at by an as was not its but all any each them were would".split()
    ),
    "fr": frozenset("le la les des et est une un du que qui dans pour sur avec vous nous pas sont ce aux ou".split()),
    "de": frozenset("der die das und ist nicht mit sich auf für den dem ein eine zu von sie es auch wird".split()),
    "it": frozenset("il lo la gli le di che è e un una per con non sono nel della del alla questo si".split()),
    "pt": frozenset("o os as de que e do da em um uma para com não se na no por mais dos das você".split()),
    "es": frozenset("el la los las de que y en un una para con no se por del al lo como más su sus es".split()),
}
_RE_PALABRA = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)


def palabras(texto: str) -> list[str]:
    return [p.lower() for p in _RE_PALABRA.findall(texto)]


def proporciones_idioma(texto: str) -> dict[str, float]:
    ps = palabras(texto)
    if not ps:
        return {}
    cuenta = Counter(ps)
    total = len(ps)
    return {idioma: sum(cuenta[w] for w in vocab) / total for idioma, vocab in PALABRAS_FRECUENTES.items()}


# Escrituras que delatan el idioma por sí solas (rangos Unicode).
_ESCRITURAS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ja", re.compile(r"[\u3040-\u30ff]")),  # hiragana/katakana (antes que el chino: el japonés también usa kanji)
    ("ko", re.compile(r"[\uac00-\ud7af]")),  # hangul
    ("zh", re.compile(r"[\u4e00-\u9fff]")),  # ideogramas CJK
    ("uk", re.compile(r"[іїєґІЇЄҐ]")),  # letras exclusivas del ucraniano
    ("ru", re.compile(r"[\u0400-\u04ff]")),  # cirílico
    ("el", re.compile(r"[\u0370-\u03ff]")),  # griego
)


def _por_escritura(texto: str) -> str | None:
    letras = sum(c.isalpha() for c in texto)
    if not letras:
        return None
    for idioma, patron in _ESCRITURAS:
        n = len(patron.findall(texto))
        # El ucraniano se distingue del ruso por unas pocas letras exclusivas.
        if (idioma == "uk" and n >= 3) or n / letras >= 0.2:
            return idioma
    return None


def detectar_idioma(texto: str, por_defecto: str = "en") -> str:
    """Idioma de origen: primero por escritura (CJK, cirílico, griego) y luego por palabras frecuentes."""
    por_escritura = _por_escritura(texto)
    if por_escritura:
        return por_escritura
    props = proporciones_idioma(texto)
    if not props:
        return por_defecto
    idioma, valor = max(props.items(), key=lambda kv: kv[1])
    return idioma if valor >= 0.08 else por_defecto


def numero_paginas(pdf: Path) -> int:
    with pymupdf.open(pdf) as doc:
        return doc.page_count


def es_pdf_valido(pdf: Path) -> bool:
    if not pdf.is_file() or pdf.stat().st_size == 0:
        return False
    try:
        with pymupdf.open(pdf) as doc:
            return doc.page_count > 0 and not doc.needs_pass
    except Exception:  # noqa: BLE001
        return False


def analizar_paginas(especificacion: str | None, total: int) -> list[int]:
    """'1-3,5,8-' → [1,2,3,5,8,…,total] (base 1). Vacío = todas. Lanza ValueError si no es válida."""
    if not especificacion or not especificacion.strip():
        return list(range(1, total + 1))
    elegidas: set[int] = set()
    for trozo in especificacion.replace(" ", "").split(","):
        if not trozo:
            continue
        if not re.fullmatch(r"\d*-?\d*", trozo) or trozo == "-":
            raise ValueError(tr("Rango de páginas no válido: «{rango}». Usa algo como 1-3,5,8-10.", rango=trozo))
        if "-" in trozo:
            ini_s, fin_s = trozo.split("-", 1)
            ini = int(ini_s) if ini_s else 1
            fin = int(fin_s) if fin_s else total
            if ini < 1 or fin < ini:
                raise ValueError(tr("Rango de páginas no válido: «{rango}».", rango=trozo))
            elegidas.update(range(ini, min(fin, total) + 1))
        else:
            n = int(trozo)
            if n < 1:
                raise ValueError(tr("Número de página no válido: «{n}».", n=trozo))
            if n <= total:
                elegidas.add(n)
    if not elegidas:
        raise ValueError(tr("El rango «{rango}» no coincide con ninguna página (el PDF tiene {total}).", rango=especificacion, total=total))
    return sorted(elegidas)


def compactar_paginas(paginas: list[int]) -> str:
    """[1,2,3,5] → '1-3,5' (formato que entiende BabelDOC)."""
    if not paginas:
        return ""
    trozos: list[str] = []
    ini = prev = paginas[0]
    for p in paginas[1:] + [None]:  # type: ignore[list-item]
        if p is not None and p == prev + 1:
            prev = p
            continue
        trozos.append(str(ini) if ini == prev else f"{ini}-{prev}")
        if p is not None:
            ini = prev = p
    return ",".join(trozos)


def texto_muestra(pdf: Path, paginas: list[int], max_chars: int = 6000) -> str:
    trozos: list[str] = []
    with pymupdf.open(pdf) as doc:
        for n in paginas:
            trozos.append(doc[n - 1].get_text("text"))
            if sum(map(len, trozos)) >= max_chars:
                break
    return "\n".join(trozos)[:max_chars]


def familia_tipografica(pdf: Path, paginas: list[int], muestra: int = 8) -> str:
    """'serif' o 'sans-serif' según la letra dominante del texto original (PyMuPDF marca cada
    fragmento con remates en el bit 4 de `flags`). BabelDOC no puede reutilizar las fuentes del PDF
    (suelen venir recortadas, sin ñ ni tildes), pero sí elegir una familia parecida."""
    con = sin = 0
    with pymupdf.open(pdf) as doc:
        for n in paginas[:muestra]:
            for bloque in doc[n - 1].get_text("dict")["blocks"]:
                for linea in bloque.get("lines", []):
                    for s in linea["spans"]:
                        k = len(s["text"].strip())
                        if s["flags"] & 4:
                            con += k
                        else:
                            sin += k
    return "serif" if con >= sin else "sans-serif"


def estimar_peticiones(pdf: Path, paginas: list[int], lotes_por_peticion: int = 1) -> dict[str, int]:
    """Estimación orientativa del coste antes de traducir.

    Calibrado con mediciones reales: ~2,5 bloques de texto de PyMuPDF por lote de BabelDOC (las
    celdas de tabla cuentan como bloques sueltos). Con el agrupador, cada petición junta de media la
    mitad de `lotes_por_peticion` (los lotes llegan escalonados) más un par de reintentos sueltos:
    10 páginas → 69 lotes → 19 peticiones medidas (estimación: 20).
    """
    bloques = caracteres = 0
    with pymupdf.open(pdf) as doc:
        for n in paginas:
            for b in doc[n - 1].get_text("blocks"):
                texto = b[4].strip()
                if len(texto) >= 2:
                    bloques += 1
                    caracteres += len(texto)
    lotes = max(1, round(bloques / 2.5 + 0.49)) if bloques else 0
    if lotes and lotes_por_peticion > 1:
        peticiones = min(lotes, -(-lotes * 2 // lotes_por_peticion) + 2)
    else:
        peticiones = lotes
    return {"peticiones": peticiones, "caracteres": caracteres, "paginas": len(paginas)}



# ─── ocr ───────────────────────────────────────────────────────────────────────────────────────

MIN_CHARS_TEXTO = 40  # por debajo, una página con imágenes se considera escaneada


@dataclass
class AnalisisEscaneo:
    escaneado: bool
    paginas_sin_texto: int
    paginas_analizadas: int
    media_caracteres: float


def analizar_escaneo(pdf: Path, paginas: list[int]) -> AnalisisEscaneo:
    """Un PDF es «escaneado» si ≥80 % de las páginas tienen imágenes pero casi nada de texto."""
    sin_texto = 0
    total_chars = 0
    with pymupdf.open(pdf) as doc:
        for n in paginas:
            pagina = doc[n - 1]
            chars = len(pagina.get_text("text").strip())
            total_chars += chars
            tiene_imagen = bool(pagina.get_images(full=False))
            if chars < MIN_CHARS_TEXTO and tiene_imagen:
                sin_texto += 1
    analizadas = max(len(paginas), 1)
    media = total_chars / analizadas
    escaneado = sin_texto / analizadas >= 0.8 or (media < 15 and sin_texto > 0)
    return AnalisisEscaneo(escaneado, sin_texto, analizadas, media)


_motor_ocr = None
_lock_ocr = threading.Lock()


def _obtener_motor_ocr():
    """Carga RapidOCR una sola vez por proceso (la primera vez descarga sus modelos)."""
    global _motor_ocr
    with _lock_ocr:
        if _motor_ocr is None:
            from rapidocr import RapidOCR

            _motor_ocr = RapidOCR(params={"Global.model_root_dir": str(carpeta_modelos_ocr())})
        return _motor_ocr


def carpeta_modelos_ocr() -> Path:
    """Carpeta de los modelos de RapidOCR: la del paquete si ya los trae (el programa compilado los
    lleva dentro) y se puede usar; si no, una de la carpeta de datos, que siempre admite escribir (la
    AppImage es de solo lectura y en Windows el programa puede estar en una carpeta protegida)."""
    import os

    import rapidocr

    del_paquete = Path(rapidocr.__file__).parent / "models"
    if any(del_paquete.glob("*.onnx")) or (del_paquete.is_dir() and os.access(del_paquete, os.W_OK)):
        return del_paquete
    propia = system.carpeta_datos() / "ocr-models"
    propia.mkdir(parents=True, exist_ok=True)
    return propia


def _escribir_capa_ocr(pagina: pymupdf.Page, cajas, textos, escala: float) -> None:
    """Escribe el texto reconocido, invisible, encima de la imagen. Todas las líneas de cuerpo usan el
    MISMO tamaño (el habitual de la página) y cada una se estira a la anchura que ocupa en la imagen:
    BabelDOC junta en párrafos las líneas seguidas de igual tamaño; con un tamaño distinto por línea
    traducía cada línea suelta («…paraphrase the» / «follow»)."""
    import statistics

    lineas = []
    for caja, texto in zip(cajas, textos, strict=False):
        texto = (texto or "").strip()
        if not texto:
            continue
        xs = [float(p[0]) / escala for p in caja]
        ys = [float(p[1]) / escala for p in caja]
        lineas.append((min(xs), min(ys), max(xs), max(ys), texto))
    if not lineas:
        return
    habitual = statistics.median(y1 - y0 for _x0, y0, _x1, y1, _t in lineas)
    for x0, y0, x1, y1, texto in lineas:
        alto = max(y1 - y0, 6.0)
        # Las líneas de cuerpo (hasta un 35 % más altas o bajas que la habitual) comparten tamaño;
        # títulos y notas conservan el suyo.
        base = habitual if abs(alto - habitual) <= habitual * 0.35 else alto
        tam = max(4.0, min(base * 0.8, 36.0))
        ancho = pymupdf.get_text_length(texto, fontname="helv", fontsize=tam)
        origen = pymupdf.Point(x0, y1 - alto * 0.2)
        estirar = (origen, pymupdf.Matrix((x1 - x0) / ancho, 1)) if ancho > 0 else None
        # render_mode=3: texto invisible sobre la imagen (seleccionable y traducible).
        pagina.insert_text(origen, texto, fontsize=tam, fontname="helv", render_mode=3, morph=estirar)


def aplicar_ocr(origen: Path, destino: Path, paginas: list[int], parar: threading.Event | None = None) -> int:
    """Añade una capa de texto invisible a las páginas sin texto. Devuelve cuántas se procesaron."""
    motor = _obtener_motor_ocr()
    escala = 2.0  # ~144 ppp: buena precisión sin disparar la memoria
    procesadas = 0
    with pymupdf.open(origen) as doc:
        for n in paginas:
            if parar is not None and parar.is_set():
                raise InterruptedError("OCR cancelado")
            pagina = doc[n - 1]
            if len(pagina.get_text("text").strip()) >= MIN_CHARS_TEXTO:
                continue
            pix = pagina.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=False)
            resultado = motor(pix.tobytes("png"))
            cajas = getattr(resultado, "boxes", None)
            textos = getattr(resultado, "txts", None)
            if cajas is None or textos is None or len(textos) == 0:
                log.warning("Página %d: el OCR no ha encontrado texto.", n)
                continue
            _escribir_capa_ocr(pagina, cajas, textos, escala)
            procesadas += 1
            log.info("Página %d: OCR con %d líneas de texto.", n, len(textos))
        doc.save(destino, garbage=4, deflate=True)
    return procesadas



# ─── verificacion ──────────────────────────────────────────────────────────────────────────────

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
        for p, m in zip(datos["paginas"], self.paginas, strict=False):
            p["sospechosa"] = m.sospechosa
        return datos


def _normalizar(texto: str) -> str:
    return RE_GUION_FINAL.sub(r"\1\2", texto)


def _ngramas(ps: list[str], n: int = 4) -> set[tuple[str, ...]]:
    return {tuple(ps[i : i + n]) for i in range(len(ps) - n + 1)}


def _muestras(texto_original: str, gramas_comunes: set[tuple[str, ...]], maximo: int = 3, minimo: int = 5) -> list[str]:
    """Fragmentos del original (≥ `minimo` palabras seguidas) que reaparecen intactos en la traducción."""
    texto = _normalizar(texto_original)
    coincidencias = list(_RE_PALABRA.finditer(texto))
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
    ps = palabras(fragmento)
    largas = [p for p in ps if len(p) >= 3]
    vocab = PALABRAS_FRECUENTES.get(lang_in)
    if vocab:
        return len(ps) >= 5 and sum(p in vocab for p in ps) >= 2
    return len(largas) >= 6


def _es_cjk(lang_out: str) -> bool:
    try:
        return i18n.destino(lang_out).cjk
    except ValueError:
        return i18n.base(lang_out) in ("zh", "ja", "ko")


def analizar_pagina(
    numero: int, texto_original: str, texto_traducido: str, lang_in: str = "en", lang_out: str = i18n.DESTINO_POR_DEFECTO
) -> MetricaPagina:
    original = _normalizar(texto_original).strip()
    traducido = _normalizar(texto_traducido).strip()
    co, ct = len(original), len(traducido)
    proporcion = ct / co if co else (1.0 if ct == 0 else 2.0)

    g_orig = _ngramas(palabras(original))
    g_trad = _ngramas(palabras(traducido))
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
        vocab = PALABRAS_FRECUENTES.get(lang_in)
        ps = palabras(traducido)
        if vocab and not i18n.mismo_idioma(lang_in, lang_out) and len(ps) >= 40:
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
    lang_out: str = i18n.DESTINO_POR_DEFECTO,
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
            g = len(_ngramas(palabras(_normalizar(t_orig))))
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


# ─── Visor: capa de texto y búsqueda ─────────────────────────────────────────────────────────────
def palabras_pagina(ruta: Path, numero: int) -> dict:
    """Palabras de una página con su posición (en puntos), para la capa de texto seleccionable del visor."""
    with pymupdf.open(ruta) as doc:
        if not 1 <= numero <= doc.page_count:
            raise ValueError(N_("Esa página no existe."))
        pag = doc[numero - 1]
        palabras = [[round(w[0], 1), round(w[1], 1), round(w[2], 1), round(w[3], 1), w[4]]
                    for w in pag.get_text("words")]
        return {"ancho": round(pag.rect.width, 1), "alto": round(pag.rect.height, 1), "palabras": palabras}


def _normal(texto: str) -> str:
    """Minúsculas y sin tildes ni puntuación de los bordes («Fate,» → «fate»; «Destíno» → «destino»)."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")
    return sin_tildes.strip(".,;:!?¡¿()[]{}«»\"'“”‘’…—–-*")


def _seccion(toc: list, pagina: int) -> str:
    """Título de la última entrada del índice (marcadores) que empieza en o antes de `pagina`."""
    actual = ""
    for _nivel, titulo, p in toc:
        if 0 < p <= pagina:
            actual = titulo
        elif p > pagina:
            break
    return actual


def buscar_en_pdf(ruta: Path, consulta: str, paginas: list[int], toc: list | None = None, maximo: int = 500) -> list[dict]:
    """Apariciones de `consulta` en las páginas dadas, en orden de lectura. Busca palabras completas (sin
    distinguir mayúsculas ni tildes: «fate» no encuentra «Fatesworn»); cada aparición lleva sus recuadros
    (para resaltarla), un extracto y la sección del manual donde está."""
    claves = [_normal(t) for t in consulta.split() if _normal(t)]
    if not claves:
        return []
    salida: list[dict] = []
    with pymupdf.open(ruta) as doc:
        toc = toc if toc is not None else doc.get_toc(simple=True)
        for numero in paginas:
            if not 1 <= numero <= doc.page_count:
                continue
            pag = doc[numero - 1]
            palabras = pag.get_text("words")
            normales = [_normal(w[4]) for w in palabras]
            for i in range(len(palabras) - len(claves) + 1):
                if normales[i:i + len(claves)] != claves:
                    continue
                grupo = palabras[i:i + len(claves)]
                cajas: list[list[float]] = []
                for w in grupo:  # un recuadro por línea (una búsqueda de varias palabras puede partirse)
                    if cajas and abs(cajas[-1][1] - w[1]) < 2:
                        cajas[-1][2] = max(cajas[-1][2], w[2])
                    else:
                        cajas.append([w[0], w[1], w[2], w[3]])
                antes = " ".join(w[4] for w in palabras[max(0, i - 8):i])
                despues = " ".join(w[4] for w in palabras[i + len(claves):i + len(claves) + 10])
                salida.append({"pagina": numero, "cajas": [[round(v, 1) for v in c] for c in cajas],
                               "ancho": round(pag.rect.width, 1), "alto": round(pag.rect.height, 1),
                               "antes": antes, "texto": " ".join(w[4] for w in grupo), "despues": despues,
                               "seccion": _seccion(toc, numero)})
                if len(salida) >= maximo:
                    return salida
    return salida
