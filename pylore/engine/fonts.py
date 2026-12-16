"""Respetar las fuentes del original en el texto traducido.

BabelDOC escribe toda la traducción con Noto Serif o Noto Sans: no puede usar otras fuentes (su
motor en Rust solo admite las que trae «perfiladas») y las fuentes del PDF suelen venir recortadas a
las letras del original (sin «ñ» ni tildes). PyLore lo corrige después de cada tramo:

1. **Identificar.** Para cada párrafo que BabelDOC escribió en Noto, se mira en la página original qué
   fuente había en ese sitio (así se respetan por separado títulos, cuerpo y recuadros).
2. **Elegir** (`elegir`), por este orden:
   - la propia fuente del PDF, si trae TODAS las letras de ese párrafo traducido;
   - la misma familia instalada en el equipo;
   - una equivalente de las que suele haber en Windows o Linux (`SIMILARES`: Book Antiqua → Palatino
     Linotype o P052, Times → Times New Roman o Liberation Serif, Myriad → Segoe UI o Arial…).
   Si no hay nada parecido, el párrafo se queda en Noto.
3. **Reescribir** el párrafo con esa fuente, con sus negritas, cursivas, tamaño, color y alineación
   (como una corrección a mano: `corrections.corregir_pagina`).
"""

from __future__ import annotations

import functools
import io
import logging
import os
import re
import shutil
import statistics
import sys
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from . import layout

log = logging.getLogger(__name__)

ESTILOS = ("regular", "bold", "italic", "bolditalic")
_PALABRAS_ESTILO = {"bold", "italic", "oblique", "regular", "semibold", "demibold", "demi", "black", "heavy",
                    "light", "medium", "condensed", "narrow", "extended", "book"}
# Anchuras y grosores que hacen de una variante otra familia a efectos de sustituir: una Myriad Pro
# Condensed no vale por la Myriad Pro normal (ni una Light por la Regular).
_VARIANTES = (("condensed", re.compile(r"cond|narrow|compressed")),  # «Condensed», «CondIt», «SemiboldCond»
              ("extended", re.compile(r"extended|expanded|wide")),
              ("light", re.compile(r"light|thin|hairline")))
_SUFIJO_PEGADO = re.compile(r"(?<=[a-z0-9])(BoldItalic|BoldOblique|Bold|Italic|Oblique|Regular|Semibold|Black|Heavy|"
                            r"It|PSMT|MT|PS|Std|Pro|LT)$")

# Familias equivalentes que suele haber en Windows (con o sin Office) o en Linux, de la más parecida a la
# menos. Claves y valores normalizados con `normalizar`.
SIMILARES: dict[str, list[str]] = {
    "bookantiqua": ["bookantiqua", "palatinolinotype", "palatino", "p052", "texgyrepagella", "urwpalladiol"],
    "palatino": ["palatinolinotype", "palatino", "bookantiqua", "p052", "texgyrepagella", "urwpalladiol"],
    "palatinolinotype": ["palatinolinotype", "palatino", "bookantiqua", "p052", "texgyrepagella"],
    "garamond": ["garamond", "ebgaramond", "adobegaramond", "cormorantgaramond", "bookantiqua", "palatinolinotype", "p052"],
    "adobegaramond": ["adobegaramond", "garamond", "ebgaramond", "bookantiqua", "palatinolinotype", "p052"],
    "agaramond": ["adobegaramond", "garamond", "ebgaramond", "bookantiqua", "palatinolinotype", "p052"],
    "minion": ["minion", "crimsonpro", "crimsontext", "georgia", "bookantiqua", "palatinolinotype", "p052"],
    "times": ["timesnewroman", "times", "liberationserif", "nimbusroman", "texgyretermes", "tinos"],
    "timesnewroman": ["timesnewroman", "times", "liberationserif", "nimbusroman", "texgyretermes", "tinos"],
    "georgia": ["georgia", "gelasio", "bookantiqua", "palatinolinotype", "p052"],
    "baskerville": ["baskervilleoldface", "librebaskerville", "baskerville", "bookantiqua", "palatinolinotype", "p052"],
    "goudyoldstyle": ["goudyoldstyle", "sortsmillgoudy", "bookantiqua", "palatinolinotype", "p052"],
    "bookman": ["bookmanoldstyle", "urwbookman", "texgyrebonum", "bookman"],
    "bookmanoldstyle": ["bookmanoldstyle", "urwbookman", "texgyrebonum", "bookman"],
    "centuryschoolbook": ["centuryschoolbook", "c059", "texgyreschola"],
    "century": ["century", "centuryschoolbook", "c059", "texgyreschola"],
    "helvetica": ["arial", "helvetica", "liberationsans", "nimbussans", "arimo"],
    "arial": ["arial", "liberationsans", "helvetica", "nimbussans", "arimo"],
    "myriad": ["myriad", "segoeui", "calibri", "opensans", "sourcesanspro", "arial", "liberationsans"],
    "futura": ["futura", "centurygothic", "urwgothic"],
    "gillsans": ["gillsans", "gillsansmt", "calibri", "arial"],
    "optima": ["optima", "urwclassico", "candara"],
    "trebuchet": ["trebuchetms", "trebuchet"],
    "verdana": ["verdana", "dejavusans"],
    "tahoma": ["tahoma", "verdana", "dejavusans"],
    "calibri": ["calibri", "carlito"],
    "cambria": ["cambria", "caladea"],
    "frizquadrata": ["frizquadrata", "friz"],
}


def normalizar(nombre: str) -> str:
    """Familia de una fuente, comparable: «WIVTMU+BookAntiqua-Bold» → «bookantiqua»; «Palatino Linotype
    Bold» → «palatinolinotype»; «TimesNewRomanPSMT» y «Times New Roman» → «timesnewroman».

    - Nombre PostScript («Times-Roman», «MinionPro-It»): el estilo va tras el guion.
    - Nombre completo («Liberation Serif Bold Italic»): el estilo son las últimas palabras.
    - Sufijos pegados («ArialMT», «MinionPro», «BookAntiquaBold»): se quitan."""
    nombre = re.sub(r"^[A-Z]{6}\+", "", (nombre or "").strip())
    if "-" in nombre:
        base, estilo = nombre.split("-", 1)
    elif "," in nombre:
        base, estilo = nombre.split(",", 1)
    else:
        palabras = nombre.split()
        # «P052 Roman»: «Roman» es el estilo si es la última palabra (no en «Times New Roman»; y en
        # «Nimbus Roman Regular» el estilo es «Regular» y «Roman» forma parte de la familia).
        if len(palabras) > 1 and palabras[-1].lower() == "roman" and palabras[-2].lower() != "new":
            palabras.pop()
        quitadas = []
        while len(palabras) > 1 and palabras[-1].lower() in _PALABRAS_ESTILO:
            quitadas.insert(0, palabras.pop())
        base, estilo = "".join(palabras), " ".join(quitadas)
    anterior = None
    while anterior != base and len(base) > 3:
        anterior = base
        base = _SUFIJO_PEGADO.sub("", base) or anterior
    clave = re.sub(r"[^a-z0-9]", "", base.lower())
    estilo = estilo.lower()
    for variante, patron in _VARIANTES:
        if patron.search(estilo) and not clave.endswith(variante):
            clave += variante
    return clave


_ABREVIATURAS = {"it", "bd", "cond", "roman", "md", "lt", "bk", "semi", "ultra", "extra", "cn", "condit", "boldit"}


def nombre_familia(nombre: str) -> str:
    """Nombre para mostrar, sin el estilo: «C059 Bold Italic» → «C059»; «MyriadPro-Regular» → «Myriad Pro»;
    «Myriad Pro Condensed» se queda así (es otra anchura)."""
    nombre = re.sub(r"^[A-Z]{6}\+", "", (nombre or "").strip())
    if "-" in nombre:
        base, resto = nombre.split("-", 1)
        trozos = [x.lower() for x in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", resto)]
        # «MyriadPro-CondIt» → «Myriad Pro» (lo de detrás es el estilo); «JI-Pipals» es todo nombre.
        nombre = base if trozos and all(x in _PALABRAS_ESTILO | _ABREVIATURAS for x in trozos) else nombre.replace("-", " ")
        return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", nombre)
    palabras = nombre.split()
    while len(palabras) > 1 and palabras[-1].lower() in _PALABRAS_ESTILO - {"condensed", "narrow", "extended", "light"}:
        palabras.pop()
    return " ".join(palabras)


def estilo_de(nombre: str, negrita: bool, cursiva: bool) -> str:
    n = nombre.lower()
    negrita = negrita or any(p in n for p in ("bold", "black", "heavy", "semibold", "demi"))
    cursiva = cursiva or any(p in n for p in ("italic", "oblique")) or n.endswith("-it")
    return ("bold" if negrita else "") + ("italic" if cursiva else "") or "regular"


@dataclass
class Familia:
    nombre: str
    archivos: dict[str, Path] = field(default_factory=dict)  # estilo → archivo
    # Fuente sacada del PDF: suele venir recortada a las letras del original y, peor, con letras que
    # «existen» pero sin dibujo (la «á» de un PDF en inglés): hay que comprobarlas dibujándolas.
    recortada: bool = False

    def tiene(self, texto: str, estilos: set[str]) -> bool:
        """¿Tienen sus archivos todas las letras de `texto` (en los estilos que usa el párrafo)?"""
        for e in estilos | {"regular"}:
            ruta = self.archivos.get(e) or self.archivos.get("regular")
            if ruta is None or not _cubre(str(ruta), texto, self.recortada):
                return False
        return True


@functools.lru_cache(maxsize=512)
def _fuente(ruta: str) -> pymupdf.Font | None:
    try:
        return pymupdf.Font(fontfile=ruta)
    except Exception:  # noqa: BLE001
        return None


def _cubre(ruta: str, texto: str, dibujando: bool = False) -> bool:
    fuente = _fuente(ruta)
    if fuente is None:
        return False
    letras = {c for c in texto if not c.isspace()}
    if not all(fuente.has_glyph(ord(c)) for c in letras):
        return False
    return not dibujando or all(_dibuja(ruta, c) for c in letras)


# ─── Dibujo de las letras ─────────────────────────────────────────────────────────────────────
_TINTA = bytes(1 if i < 128 else 0 for i in range(256))  # gris → 1 si hay tinta (un byte por píxel)


def _mascara(fuente: pymupdf.Font, letras: str, tamano: float = 32.0) -> tuple[int, int]:
    """Las letras dibujadas en fila, cada una en su casilla y sobre la misma línea base, como un entero
    con un byte por píxel (1 = tinta) para compararlas deprisa. Devuelve (máscara, ancho en píxeles)."""
    casilla = tamano * 1.5
    doc = pymupdf.open()
    try:
        pagina = doc.new_page(width=max(casilla * len(letras), 1), height=tamano * 1.6)
        escritor = pymupdf.TextWriter(pagina.rect)
        for i, c in enumerate(letras):
            escritor.append((i * casilla + tamano * 0.25, tamano * 1.15), c, font=fuente, fontsize=tamano)
        escritor.write_text(pagina)
        imagen = pagina.get_pixmap(colorspace=pymupdf.csGRAY, alpha=False)
        return int.from_bytes(imagen.samples.translate(_TINTA), "big"), imagen.width
    finally:
        doc.close()


@functools.lru_cache(maxsize=65536)
def _dibuja(ruta: str, c: str) -> bool:
    """¿La fuente dibuja de verdad la letra `c`? (no basta con que la tenga en su tabla de letras)."""
    fuente = _fuente(ruta)
    if fuente is None or not fuente.has_glyph(ord(c)):
        return False
    try:
        return _mascara(fuente, c, 24.0)[0] != 0
    except Exception:  # noqa: BLE001 - letra que no se puede dibujar: como si no la tuviera
        return False


# ─── Fuentes del sistema ──────────────────────────────────────────────────────────────────────
def carpetas_sistema() -> list[Path]:
    if sys.platform.startswith("win"):
        carpetas = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"]
        if os.environ.get("LOCALAPPDATA"):
            carpetas.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts")
        return carpetas
    if sys.platform == "darwin":
        return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library" / "Fonts"]
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local" / "share" / "fonts",
            Path.home() / ".fonts"]


# Estilo por la terminación del archivo («Ubuntu-B.ttf», «DejaVuSans-BoldOblique.ttf»). Hay familias cuyos
# archivos dicen todos «Regular» por dentro; sin esto se tomaba el primero (la negrita) por el normal.
_ESTILO_ARCHIVO = {
    "r": "regular", "regular": "regular", "roman": "regular", "book": "regular",
    "b": "bold", "bd": "bold", "bold": "bold",
    "i": "italic", "ri": "italic", "it": "italic", "italic": "italic", "oblique": "italic",
    "bi": "bolditalic", "z": "bolditalic", "boldit": "bolditalic", "bolditalic": "bolditalic", "boldoblique": "bolditalic",
}
# Otros pesos y anchuras: no son ninguno de los cuatro estilos (una «-L» no puede pasar por la normal).
_OTRO_PESO_ARCHIVO = {"l", "li", "m", "mi", "c", "th", "thi", "light", "medium", "thin", "black", "heavy", "condensed",
                      "lightitalic", "mediumitalic", "thinitalic", "semibold", "extrabold", "extralight", "narrow"}


def es_variable(ruta: Path) -> bool:
    """¿Fuente variable (con tabla «fvar»)? MuPDF solo dibuja su estilo por defecto: en Ubuntu reciente
    «Ubuntu-B.ttf» es un enlace a «Ubuntu[wdth,wght].ttf» y la «negrita» salía en normal."""
    try:
        with open(ruta, "rb") as f:
            cabecera = f.read(12)
            if len(cabecera) < 12:
                return False
            tablas = f.read(16 * int.from_bytes(cabecera[4:6], "big"))
    except OSError:
        return False
    return any(tablas[i:i + 4] == b"fvar" for i in range(0, len(tablas), 16))


def _estilo_por_archivo(ruta: Path) -> str | None:
    """El estilo que dice el nombre del archivo; «» si es otro peso; None si no dice nada."""
    if "-" not in ruta.stem:
        return None
    sufijo = re.sub(r"\[.*\]$", "", ruta.stem.rsplit("-", 1)[1]).lower()
    if sufijo in _OTRO_PESO_ARCHIVO:
        return ""
    return _ESTILO_ARCHIVO.get(sufijo)


@functools.lru_cache(maxsize=4)
def indice_sistema(carpetas: tuple[Path, ...] | None = None) -> dict[str, Familia]:
    """Familias de fuentes instaladas (solo TrueType/OpenType de un único estilo por archivo)."""
    familias: dict[str, Familia] = {}
    for carpeta in carpetas or tuple(carpetas_sistema()):
        if not carpeta.is_dir():
            continue
        for ruta in sorted(carpeta.rglob("*")):
            if ruta.suffix.lower() not in (".ttf", ".otf"):
                continue
            fuente = _fuente(str(ruta))
            if fuente is None or not fuente.name:
                continue
            # Una fuente variable da solo su estilo por defecto, diga lo que diga el nombre del archivo.
            por_archivo = None if es_variable(ruta) else _estilo_por_archivo(ruta)
            if por_archivo == "":
                continue
            estilo = por_archivo or estilo_de(fuente.name, bool(fuente.is_bold), bool(fuente.is_italic))
            claves = {normalizar(fuente.name)}
            if "-" in ruta.stem:  # «P052-Roman.otf», «LiberationSerif-Bold.ttf»: también por el nombre del archivo
                claves.add(normalizar(ruta.stem))
            for clave in claves:
                familias.setdefault(clave, Familia(nombre_familia(fuente.name))).archivos.setdefault(estilo, ruta)
    return familias


# ─── Fuentes del propio PDF ───────────────────────────────────────────────────────────────────
def extraer_del_pdf(doc: pymupdf.Document, paginas: list[int], carpeta: Path) -> dict[str, Familia]:
    """Fuentes TrueType/OpenType incrustadas en esas páginas, guardadas en `carpeta`, por familia."""
    familias: dict[str, Familia] = {}
    vistas: set[int] = set()
    carpeta.mkdir(parents=True, exist_ok=True)
    for n in paginas:
        if not 1 <= n <= doc.page_count:
            continue
        for xref, ext, _tipo, base, *_resto in doc[n - 1].get_fonts():
            if xref in vistas or ext not in ("ttf", "otf"):
                continue
            vistas.add(xref)
            try:
                _nombre, ext2, _t, contenido = doc.extract_font(xref)
            except Exception:  # noqa: BLE001
                continue
            if not contenido:
                continue
            ruta = carpeta / f"pdf-{xref}.{ext2 or ext}"
            ruta.write_bytes(contenido)
            limpio = re.sub(r"^[A-Z]{6}\+", "", base)
            familia = familias.setdefault(normalizar(limpio), Familia(limpio, recortada=True))
            familia.archivos.setdefault(estilo_de(limpio, False, False), ruta)
    return familias


# ─── Elección ─────────────────────────────────────────────────────────────────────────────────
def candidatas(nombre_original: str, del_pdf: dict[str, Familia], sistema: dict[str, Familia]) -> list[Familia]:
    """Familias a probar para un texto que en el original iba en `nombre_original`, de mejor a peor: la
    misma familia instalada en el equipo (completa), la del propio PDF (si dibuja todas las letras) y las
    equivalentes habituales."""
    clave = normalizar(nombre_original)
    salida = []
    if clave in sistema:
        salida.append(sistema[clave])
    if clave in del_pdf:
        salida.append(del_pdf[clave])
    # «garamondpremier» → las de «garamond»: la clave conocida más larga con la que empieza.
    conocida = clave if clave in SIMILARES else max((k for k in SIMILARES if clave.startswith(k)), key=len, default=clave)
    for alternativa in SIMILARES.get(conocida, []):
        if alternativa in sistema and sistema[alternativa] not in salida:
            salida.append(sistema[alternativa])
    return salida


def elegir(nombre_original: str, texto: str, estilos: set[str], del_pdf: dict[str, Familia],
           sistema: dict[str, Familia]) -> Familia | None:
    for familia in candidatas(nombre_original, del_pdf, sistema):
        if familia.tiene(texto, estilos):
            return familia
    return None


# ─── Una fuente por familia para todo el documento ────────────────────────────────────────────
# Letras que necesita cada idioma de destino además de las del original (por su código base). Con ellas
# se decide si una fuente sirve para TODO el documento, antes de traducir: así nunca se mezclan dos
# fuentes en un mismo texto (unas palabras en una y otras en otra).
_COMUNES = "«»“”‘’—–…¡¿"
LETRAS_DESTINO: dict[str, str] = {
    "es": "áéíóúüñÁÉÍÓÚÜÑ", "en": "", "fr": "àâæçéèêëîïôœùûüÿÀÂÆÇÉÈÊËÎÏÔŒÙÛÜŸ",
    "de": "äöüßÄÖÜ„", "it": "àèéìíîòóùúÀÈÉÌÍÒÓÙÚ", "pt": "ãõáâàéêíóôúçÃÕÁÂÀÉÊÍÓÔÚÇ",
    "ca": "àèéíïòóúüç·ÀÈÉÍÏÒÓÚÜÇ", "gl": "áéíóúüñÁÉÍÓÚÜÑ", "eu": "ñÑ", "nl": "ëïéèöüËÏÉÈÖÜ",
    "pl": "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ„", "ru": "".join(map(chr, range(0x410, 0x450))) + "ёЁ„",
    "uk": "".join(map(chr, range(0x410, 0x450))) + "єіїґЄІЇҐ„",
}


def letras_necesarias(lang_out: str, texto_original: str = "") -> str:
    """Letras que debe dibujar una fuente para escribir la traducción a `lang_out`: las del idioma, la
    puntuación habitual y las que ya usaba el original (números, símbolos…). Vacío si el idioma usa
    otra escritura (chino, japonés, coreano): ahí se queda la letra de BabelDOC."""
    import unicodedata

    base = lang_out.replace("_", "-").split("-")[0].lower()
    if base not in LETRAS_DESTINO:
        return ""
    # Del original, solo letras, cifras y puntuación corrientes (Latin-1): un «©», un símbolo o la «ł»
    # de una dirección no deben descartar una fuente para todo el documento (ese párrafo se comprueba aparte).
    propias = {c for c in unicodedata.normalize("NFKC", texto_original)
               if ord(c) <= 0xFF and unicodedata.category(c)[0] in "LNP"}
    return "".join(sorted({c for c in LETRAS_DESTINO[base] + _COMUNES if not c.isspace()} | propias))


@dataclass
class Eleccion:
    """Con qué fuente se escribe todo el texto que en el original iba en una familia."""

    clave: str  # familia del original, normalizada
    nombre: str  # nombre del original («Marcellus-Regular»)
    letras: int  # cuántas letras del original van en ella (para ordenarlas en la interfaz)
    origen: str  # instalada | pdf | elegida | parecida | ninguna
    familia: Familia | None = None  # None: se queda la letra de BabelDOC (Noto)
    opciones: list[tuple[str, str, float]] = field(default_factory=list)  # (clave, nombre, parecido) completas
    ejemplo: dict | None = None  # {pagina, caja, texto}: un trozo del original escrito con ella
    # ¿Sirve tal cual? (instalada en el equipo, o la del PDF dibuja todas las letras, o el destino usa otra
    # escritura). Si no, sin sustituta saldrían párrafos con letras invisibles: se avisa y se deja elegir.
    completa: bool = False


LETRAS_MUESTRA = "aehmnopsgdRHE"  # letras con que se compara el parecido (las que dibuje el original)


def _dilatar(mascara: int, ancho: int) -> int:
    """La máscara engordada un píxel en cada dirección: tolera diferencias mínimas de posición."""
    fila = ancho * 8
    return mascara | (mascara << 8) | (mascara >> 8) | (mascara << fila) | (mascara >> fila)


def parecido(referencia: pymupdf.Font, candidata: pymupdf.Font, letras: str) -> float:
    """De 0 a 1, cuánto se parecen las letras de dos fuentes dibujadas al mismo tamaño sobre la misma
    línea base: forma, grosor, anchura y altura de las minúsculas cuentan a la vez."""
    a, ancho = _mascara(referencia, letras)
    b, _ = _mascara(candidata, letras)
    total = a.bit_count() + b.bit_count()
    if not a or not b or not total:
        return 0.0
    return ((a & _dilatar(b, ancho)).bit_count() + (b & _dilatar(a, ancho)).bit_count()) / total


def _familias_unicas(sistema: dict[str, Familia]) -> list[tuple[str, Familia]]:
    vistas: set[int] = set()
    salida = []
    for clave, familia in sorted(sistema.items()):
        if id(familia) not in vistas and familia.archivos.get("regular"):
            vistas.add(id(familia))
            salida.append((clave, familia))
    return salida


def parecidas(referencia: pymupdf.Font | None, sistema: dict[str, Familia], necesarias: str) -> list[tuple[str, str, float]]:
    """Familias instaladas con TODAS las letras `necesarias`, de la más parecida a `referencia` a la
    menos: [(clave, nombre, parecido)]. Sin referencia (fuente del PDF ilegible), por nombre."""
    import hashlib

    memoria = (hashlib.sha1(referencia.buffer).hexdigest() if referencia is not None else "", necesarias, id(sistema))
    if memoria in _PARECIDAS:
        return _PARECIDAS[memoria]
    muestra = _muestra(referencia) if referencia is not None else ""
    monoespaciada = bool(referencia is not None and referencia.is_monospaced)
    salida = []
    nombres: set[str] = set()
    for clave, familia in _familias_unicas(sistema):
        ruta = str(familia.archivos["regular"])
        candidata = _fuente(ruta)
        if candidata is None or familia.nombre.lower() in nombres or not _cubre(ruta, necesarias):
            continue
        if bool(candidata.is_monospaced) != monoespaciada:
            continue  # una de máquina de escribir no sustituye a una normal (ni al revés)
        try:
            valor = parecido(referencia, candidata, muestra) if muestra else 0.0
        except Exception:  # noqa: BLE001 - MuPDF no sabe escribirla en un PDF: tampoco serviría de sustituta
            log.info("Fuente del equipo descartada (no se puede escribir en el PDF): %s", ruta)
            continue
        nombres.add(familia.nombre.lower())
        salida.append((clave, familia.nombre, round(valor, 4)))
    salida.sort(key=lambda x: (-x[2], x[1].lower()))
    _PARECIDAS[memoria] = salida
    return salida


_PARECIDAS: dict[tuple, list[tuple[str, str, float]]] = {}


def _muestra(fuente: pymupdf.Font) -> str:
    """Las letras de `LETRAS_MUESTRA` que la fuente dibuja de verdad (ninguna si MuPDF no sabe dibujarla:
    entonces las parecidas se ordenan por nombre)."""
    try:
        return "".join(c for c in LETRAS_MUESTRA if fuente.has_glyph(ord(c)) and _mascara(fuente, c, 24.0)[0])
    except Exception:  # noqa: BLE001 - fuente del original que no se puede dibujar
        return ""


def _referencia(doc: pymupdf.Document, xrefs: list[int]) -> pymupdf.Font | None:
    """La fuente del original tal cual (aunque sea Type 1 o CFF), para comparar su dibujo: de sus
    recortes (un PDF puede traer varios de la misma fuente), el que dibuja más letras de muestra."""
    mejor, letras = None, 0
    for xref in xrefs:
        try:
            _n, _e, _t, contenido = doc.extract_font(xref)
            fuente = pymupdf.Font(fontbuffer=contenido) if contenido else None
        except Exception:  # noqa: BLE001 - fuente rara: se prueba la siguiente
            continue
        if fuente is not None and len(_muestra(fuente)) > letras:
            mejor, letras = fuente, len(_muestra(fuente))
    return mejor


def familias_del_original(doc: pymupdf.Document, paginas: list[int]) -> dict[str, dict]:
    """Familias usadas por el texto de esas páginas: {clave: {nombre, letras, texto, estilos, xrefs (regular
    primero), ejemplo ({pagina, caja, texto} de un trozo escrito con ella, o None)}}."""
    salida: dict[str, dict] = {}
    for n in paginas:
        if not 1 <= n <= doc.page_count:
            continue
        pagina = doc[n - 1]
        xref_de = {}
        for xref, _ext, _tipo, base, *_r in pagina.get_fonts():
            xref_de.setdefault(re.sub(r"^[A-Z]{6}\+", "", base), []).append(xref)
        for b in pagina.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                for s in ln["spans"]:
                    texto = s["text"].strip()
                    nombre = re.sub(r"^[A-Z]{6}\+", "", s["font"])
                    if not texto or nombre.startswith(("Noto", "NotoS")):
                        continue
                    datos = salida.setdefault(normalizar(nombre), {"nombre": nombre, "letras": 0, "texto": set(), "estilos": set(),
                                                                   "xrefs": [], "ejemplo": None})
                    datos["letras"] += len(texto)
                    datos["texto"].update(texto)
                    datos["estilos"].add(estilo_de(nombre, bool(s["flags"] & 16), bool(s["flags"] & 2)))
                    regular = estilo_de(nombre, False, False) == "regular"
                    # Un trozo del original escrito con ella, para enseñarla junto a las sustitutas.
                    if regular and 12 <= len(texto) <= 40 and (datos["ejemplo"] is None or len(texto) > len(datos["ejemplo"]["texto"])):
                        datos["ejemplo"] = {"pagina": n, "caja": list(s["bbox"]), "texto": texto}
                    for xref in xref_de.get(nombre, []):
                        if xref in datos["xrefs"]:
                            continue
                        if regular:
                            datos["xrefs"].insert(0, xref)
                        else:
                            datos["xrefs"].append(xref)
    return salida


def _familia_de_archivo(ruta: Path) -> Familia | None:
    fuente = _fuente(str(ruta))
    return Familia(fuente.name or ruta.stem, {"regular": ruta}) if fuente is not None else None


def planificar(original: Path, paginas: list[int], lang_out: str, carpeta: Path, elegidas: dict[str, str] | None = None,
               sistema: dict[str, Familia] | None = None, con_opciones: bool = False,
               carpeta_elegidas: Path | None = None) -> dict[str, Eleccion]:
    """Decide, antes de traducir, con qué fuente se escribe cada familia del original en TODO el
    documento, por este orden:

    1. la misma familia instalada en el equipo, si tiene todas las letras del idioma de destino (sin preguntar);
    2. la que eligió el usuario (`elegidas`: «sistema:<clave>» o «archivo:<nombre>» en `carpeta_elegidas`);
    3. la del propio PDF, si dibuja de verdad todas esas letras (raro: suele venir recortada);
    4. la instalada que más se parece a la vista (y tiene todas las letras);
    5. ninguna: se queda la letra de BabelDOC.

    `con_opciones` añade, para las que no están instaladas, la lista de sustitutas para la interfaz."""
    elegidas = elegidas or {}
    sistema = indice_sistema() if sistema is None else sistema
    plan: dict[str, Eleccion] = {}
    with pymupdf.open(original) as doc:
        del_pdf = extraer_del_pdf(doc, paginas, carpeta / "pdf")
        for clave, datos in sorted(familias_del_original(doc, paginas).items(), key=lambda x: -x[1]["letras"]):
            necesarias = letras_necesarias(lang_out, "".join(datos["texto"]))
            e = Eleccion(clave, datos["nombre"], datos["letras"], "ninguna", ejemplo=datos.get("ejemplo"))
            plan[clave] = e
            if not necesarias:
                e.completa = True
                continue
            eleccion = elegidas.get(clave, "")
            ruta = carpeta_elegidas / Path(eleccion[8:]).name if eleccion.startswith("archivo:") and carpeta_elegidas else None
            if clave in sistema and sistema[clave].tiene(necesarias, set()):
                e.origen, e.familia = "instalada", sistema[clave]
            elif eleccion.startswith("sistema:") and eleccion[8:] in sistema:
                e.origen, e.familia = "elegida", sistema[eleccion[8:]]
            elif ruta is not None and ruta.is_file() and _familia_de_archivo(ruta) is not None:
                e.origen, e.familia = "elegida", _familia_de_archivo(ruta)
            elif clave in del_pdf and del_pdf[clave].tiene(necesarias, set()):
                e.origen, e.familia = "pdf", del_pdf[clave]
            e.completa = e.origen in ("instalada", "pdf") or (e.origen == "elegida" and clave in del_pdf and del_pdf[clave].tiene(necesarias, set()))
            if e.origen == "instalada" or (e.familia is not None and not con_opciones):
                continue
            e.opciones = parecidas(_referencia(doc, datos["xrefs"]), sistema, necesarias)
            if e.familia is None and e.opciones:
                # La más parecida que tenga los estilos que usa el original: sin negrita, los títulos saldrían finos.
                completas = [o for o in e.opciones if datos.get("estilos", set()) <= set(sistema[o[0]].archivos)]
                e.origen, e.familia = "parecida", sistema[(completas or e.opciones)[0][0]]
    log.info("Fuentes: %s", "; ".join(f"{e.nombre} → {e.familia.nombre if e.familia else 'Noto'} ({e.origen})" for e in plan.values()))
    return plan


_ANALISIS: dict[tuple, list[Eleccion]] = {}
_CERROJO_ANALISIS = threading.Lock()


def analizar(original: Path, paginas: list[int], lang_out: str) -> list[Eleccion]:
    """Las familias del original con sus sustitutas posibles (sin elecciones del usuario), guardando el
    último análisis: se hace al añadir el PDF y lo reutiliza el selector de la interfaz."""
    import tempfile

    clave = (str(original), original.stat().st_mtime, tuple(paginas), lang_out)
    with _CERROJO_ANALISIS:  # lo piden a la vez el hilo que analiza al añadir y la interfaz
        if clave not in _ANALISIS:
            with tempfile.TemporaryDirectory() as tmp:
                plan = planificar(original, paginas, lang_out, Path(tmp), con_opciones=True)
            while len(_ANALISIS) >= 4:  # cada análisis ocupa poco, pero no hace falta guardar muchos
                _ANALISIS.pop(next(iter(_ANALISIS)))
            _ANALISIS[clave] = list(plan.values())
        return _ANALISIS[clave]


def ruta_de_eleccion(valor: str, sistema: dict[str, Familia], carpeta_elegidas: Path) -> Path | None:
    """El archivo (estilo normal) de una elección «sistema:<clave>» o «archivo:<nombre>»."""
    if valor.startswith("sistema:") and valor[8:] in sistema:
        return sistema[valor[8:]].archivos.get("regular")
    if valor.startswith("archivo:"):
        ruta = carpeta_elegidas / Path(valor[8:]).name
        return ruta if ruta.is_file() else None
    return None


def muestra_png(ruta: Path, texto: str, ancho: int = 560, tamano: float = 20.0) -> bytes:
    """Una línea de `texto` escrita con la fuente de `ruta`, como imagen PNG (para elegir sustituta)."""
    fuente = _fuente(str(ruta))
    if fuente is None:
        raise ValueError("fuente ilegible")
    escala = 2  # nítida en pantallas de alta densidad
    tamano = min(tamano, (ancho - 8) / max(fuente.text_length(texto, fontsize=1), 0.01))
    doc = pymupdf.open()
    try:
        pagina = doc.new_page(width=ancho, height=tamano * 1.6)
        escritor = pymupdf.TextWriter(pagina.rect)
        escritor.append((4, tamano * 1.15), texto, font=fuente, fontsize=tamano)
        escritor.write_text(pagina)
        return pagina.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=False).tobytes("png")
    finally:
        doc.close()


def plan_a_json(plan: dict[str, Familia | None]) -> dict:
    return {clave: None if f is None else {"nombre": f.nombre, "recortada": f.recortada,
                                           "archivos": {e: str(r) for e, r in f.archivos.items()}}
            for clave, f in plan.items()}


def plan_desde_json(datos: dict, sistema: dict[str, Familia] | None = None) -> dict[str, Familia | None]:
    """Plan guardado. Las familias del equipo se vuelven a buscar en el índice actual: los planes de
    versiones anteriores podían guardar la negrita como normal (familias cuyos archivos dicen todos
    «Regular» por dentro, como Ubuntu). Las sacadas del PDF y los archivos elegidos se usan tal cual."""
    por_nombre: dict[str, Familia] = {}
    if any(d and not d.get("recortada") for d in datos.values()):
        try:
            por_nombre = {f.nombre: f for f in (sistema if sistema is not None else indice_sistema()).values()}
        except Exception:  # noqa: BLE001 - sin índice se usa lo guardado, como antes
            por_nombre = {}
    salida: dict[str, Familia | None] = {}
    for clave, d in datos.items():
        if d is None:
            salida[clave] = None
            continue
        archivos = {e: Path(r) for e, r in d["archivos"].items()}
        actual = por_nombre.get(d["nombre"]) if not d.get("recortada") else None
        # Solo si es la misma familia instalada (sus archivos están en la misma carpeta): un archivo de
        # letra elegido por el usuario con el mismo nombre no se cambia.
        if actual is not None and {r.parent for r in archivos.values()} & {r.parent for r in actual.archivos.values()}:
            archivos = dict(actual.archivos)
        salida[clave] = Familia(d["nombre"], archivos, bool(d.get("recortada")))
    return salida


def de_plan(plan: dict[str, Familia | None] | None, nombre_original: str, texto: str, estilos: set[str],
            del_pdf: dict[str, Familia], sistema: dict[str, Familia]) -> Familia | None:
    """La fuente de un texto: la del plan del documento si lo hay (y dibuja todas sus letras; si no,
    ninguna, para no mezclar); sin plan, la primera candidata que sirva."""
    clave = normalizar(nombre_original)
    if plan is not None and clave in plan:
        familia = plan[clave]
        return familia if familia is not None and familia.tiene(texto, estilos) else None
    return elegir(nombre_original, texto, estilos, del_pdf, sistema)


def css(familia: Familia, carpeta: Path) -> str:
    """@font-face de la familia (sus archivos se copian a `carpeta`, de donde los lee MuPDF)."""
    reglas = []
    for estilo, ruta in familia.archivos.items():
        destino = carpeta / f"{normalizar(familia.nombre)}-{estilo}{ruta.suffix.lower()}"
        if not destino.exists():
            carpeta.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ruta, destino)
        reglas.append(f"@font-face {{font-family: pylore; src: url({destino.name}); "
                      f"font-style: {'italic' if 'italic' in estilo else 'normal'}; "
                      f"font-weight: {'bold' if 'bold' in estilo else 'normal'};}}")
    return "".join(reglas)


# ─── Negritas del original ────────────────────────────────────────────────────────────────────
_RE_NOMBRE_NEGRITA = re.compile(r"bold|black|heavy|semibold|demi|extrab|ultrab|bla[a-z]?$|blk|hvy|fat")
GROSOR_NEGRITA = 1.35  # trazo (StemV) al menos un 35 % más grueso que el del texto normal


def grosores(doc: pymupdf.Document, pagina: pymupdf.Page) -> dict[str, float]:
    """Grosor del trazo (StemV del descriptor) de cada fuente de la página, por su nombre."""
    salida = {}
    for xref, _ext, _tipo, base, *_r in pagina.get_fonts():
        descriptor = doc.xref_get_key(xref, "FontDescriptor")
        if descriptor[0] != "xref":
            hijas = doc.xref_get_key(xref, "DescendantFonts")
            m = re.search(r"(\d+) 0 R", hijas[1] or "")
            descriptor = doc.xref_get_key(int(m.group(1)), "FontDescriptor") if m else ("null", "null")
        m = re.match(r"(\d+) 0 R", descriptor[1] or "") if descriptor[0] == "xref" else None
        if m:
            valor = doc.xref_get_key(int(m.group(1)), "StemV")
            if valor[0] in ("int", "float"):
                salida[re.sub(r"^[A-Z]{6}\+", "", base)] = float(valor[1])
    return salida


def es_negrita(span: dict, grosor: dict[str, float], grosor_cuerpo: float) -> bool:
    """¿Se ve en negrita? Por sus marcas, por su nombre (Cooper Black, Heavy…) o por lo grueso de su trazo."""
    nombre = re.sub(r"^[A-Z]{6}\+", "", span["font"])
    if span["flags"] & 16 or _RE_NOMBRE_NEGRITA.search(nombre.lower()):
        return True
    trazo = grosor.get(nombre)
    return bool(trazo and grosor_cuerpo and trazo >= grosor_cuerpo * GROSOR_NEGRITA)


# ─── Reescribir los párrafos ──────────────────────────────────────────────────────────────────
@dataclass
class Original:
    """Lo que había en el original donde está un párrafo traducido."""

    fuente: str | None  # la fuente con más letras
    entrada: str = ""  # arranque en negrita («Monster wolf:», «Area 1-1d – … Guile:»), si lo había
    tamano: float = 0.0  # tamaño de letra más habitual del original ahí (0: no se sabe)
    centrado: pymupdf.Rect | None = None  # si sus líneas iban centradas: el ancho que ocupaban
    una_linea: bool = False  # el texto de ahí ocupaba una sola línea (un título en una cinta, un rótulo)


def _original_en(bloques: list[dict], caja: pymupdf.Rect, grosor: dict[str, float], grosor_cuerpo: float) -> Original:
    cuenta: Counter = Counter()
    spans = []
    con_texto: set[int] = set()  # líneas del original con texto dentro de la caja
    lineas = []  # las del bloque o bloques del original donde cae el párrafo (BabelDOC encoge la letra y a
    # veces solo ocupa la primera línea del original: con una sola no se sabe si iba centrado)
    for bloque in bloques:
        dentro = False
        for ln in bloque.get("lines", []):
            if abs(ln["dir"][1]) > 0.01:
                continue
            for s in ln["spans"]:
                r = pymupdf.Rect(s["bbox"])
                if s["text"].strip() and caja.contains((r.tl + r.br) * 0.5):
                    cuenta[s["font"]] += len(s["text"].strip())
                    spans.append(s)
                    con_texto.add(id(ln))
                    dentro = True
        if dentro:
            lineas += [pymupdf.Rect(ln["bbox"]) for ln in bloque["lines"]
                       if abs(ln["dir"][1]) <= 0.01 and any(s["text"].strip() for s in ln["spans"])]
    entrada = ""
    for s in spans:  # en orden de lectura: el arranque son los primeros fragmentos en negrita
        if not es_negrita(s, grosor, grosor_cuerpo):
            break
        entrada += s["text"]
    entrada = entrada.strip()
    if not entrada or entrada[-1] not in ":." or len(entrada) > 120 or len(spans) < 2:
        entrada = ""
    tamano = layout.tamano_dominante(spans) if spans else 0.0
    return Original(cuenta.most_common(1)[0][0] if cuenta else None, entrada, tamano, _centrado(lineas), len(con_texto) == 1)


def _centrado(lineas: list[pymupdf.Rect]) -> pymupdf.Rect | None:
    """Si las líneas del original iban centradas (varias, de distinto largo y con el mismo centro), la caja
    que ocupaban; si no, None. Con una sola línea no se puede saber."""
    if len(lineas) < 2 or max(r.width for r in lineas) - min(r.width for r in lineas) < 2:
        return None
    centros = [(r.x0 + r.x1) / 2 for r in lineas]
    if max(centros) - min(centros) > 1.5:
        return None
    caja = pymupdf.Rect(lineas[0])
    for r in lineas[1:]:
        caja |= r
    return caja


def poner_entrada_en_negrita(html_texto: str, entrada: str) -> str:
    """Si el original empezaba con un arranque en negrita y la traducción lo perdió, pone en negrita el
    arranque traducido: hasta el primer «:» (o «.»), si está a una distancia razonable."""
    if not entrada or html_texto.lstrip().startswith("<b>"):
        return html_texto
    signo = entrada[-1]
    fin = html_texto.find(signo)
    limite = int(len(entrada) * 2.5) + 20
    if fin <= 0 or fin > limite or "<" in html_texto[:fin]:
        return html_texto
    inicio = len(html_texto) - len(html_texto.lstrip())
    return f"{html_texto[:inicio]}<b>{html_texto[inicio:fin + 1]}</b>{html_texto[fin + 1:]}"


def _estilos_html(html_texto: str) -> set[str]:
    estilos = set()
    if "<b>" in html_texto:
        estilos.add("bold")
    if "<i>" in html_texto:
        estilos.add("italic")
    if re.search(r"<b>(?:(?!</b>).)*<i>|<i>(?:(?!</i>).)*<b>", html_texto):
        estilos.add("bolditalic")
    return estilos


def _es_noto(fuente: str) -> bool:
    """Texto en Noto: el que escribe BabelDOC («Noto Serif Regular») o el que recompone PyLore
    («NotoSerif-Regular»). Lo que ya lleva la fuente del original no se vuelve a tocar."""
    return layout._es_babeldoc(fuente) or fuente.startswith(("NotoSerif-", "NotoSans-"))


def _reescribible(spans: list[dict]) -> bool:
    """Como `layout._recomponible`, contando los dos tipos de Noto: casi todo en Noto y lo demás,
    caracteres corrientes (los nombres que BabelDOC deja en la letra original, sin símbolos)."""
    import unicodedata

    total = sum(len(s["chars"]) for s in spans)
    noto = sum(len(s["chars"]) for s in spans if _es_noto(s["font"]))
    if not total or noto < total * 0.7:
        return False
    for s in spans:
        if not _es_noto(s["font"]):
            if "symbol" in s["font"].lower() or "dingbat" in s["font"].lower():
                return False
            if any(unicodedata.category(c["c"])[0] not in "LNPZS" or unicodedata.category(c["c"]) == "Co" for c in s["chars"]):
                return False
    return True


class TextoVisible:
    """¿Se ve el texto del original en una zona? Hay texto tapado por imágenes o del color del fondo (marcos
    ocultos de InDesign, como «PLAYER 2 HAND AREA» bajo las cartas). Reescrito en una capa encima se
    vería, así que se compara la página dibujada con y sin su texto: si apenas cambia, estaba oculto."""

    ESCALA = 1.5
    UMBRAL = 48  # diferencia de color (0-255) a partir de la cual un punto ha cambiado
    PROPORCION = 0.05  # medido en el manual del tester: lo visible cambia un 7 % o más; lo oculto, menos de un 2,5 %

    def __init__(self, original: pymupdf.Page) -> None:
        self.original = original
        self._con: pymupdf.Pixmap | None = None
        self._sin: pymupdf.Pixmap | None = None

    def _pixmaps(self) -> tuple[pymupdf.Pixmap, pymupdf.Pixmap]:
        if self._con is None or self._sin is None:
            matriz = pymupdf.Matrix(self.ESCALA, self.ESCALA)
            self._con = self.original.get_pixmap(matrix=matriz, alpha=False)
            with pymupdf.open() as copia:
                copia.insert_pdf(self.original.parent, from_page=self.original.number, to_page=self.original.number)
                pagina = copia[0]
                pagina.add_redact_annot(pagina.rect, fill=False)
                pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
                self._sin = pagina.get_pixmap(matrix=matriz, alpha=False)
        return self._con, self._sin

    def __call__(self, caja: pymupdf.Rect) -> bool:
        import numpy as np

        con, sin = self._pixmaps()
        if (con.width, con.height) != (sin.width, sin.height):
            return True
        r = (pymupdf.Rect(caja) * self.ESCALA) & pymupdf.Rect(0, 0, con.width, con.height)
        x0, y0, x1, y1 = (int(v) for v in r)
        if x1 - x0 < 2 or y1 - y0 < 2:
            return True
        a = np.frombuffer(con.samples, np.uint8).reshape(con.height, con.width, con.n)[y0:y1, x0:x1].astype(np.int16)
        b = np.frombuffer(sin.samples, np.uint8).reshape(sin.height, sin.width, sin.n)[y0:y1, x0:x1].astype(np.int16)
        cambiados = (np.abs(a - b).max(axis=2) > self.UMBRAL).mean()
        return bool(cambiados >= self.PROPORCION)


def respetar_pagina(pagina: pymupdf.Page, original: pymupdf.Page, del_pdf: dict[str, Familia],
                    sistema: dict[str, Familia], carpeta: Path, plan: dict[str, Familia | None] | None = None,
                    reservadas: list | None = None) -> int:
    """Reescribe con la fuente del original los párrafos que BabelDOC dejó en Noto, y les devuelve el
    arranque en negrita si lo perdieron. `reservadas`: cajas que PyLore compone después (tablas, párrafos
    con iconos); ahora están vacías, pero un párrafo no puede crecer encima. Devuelve cuántos reescribe."""
    from .. import corrections

    grosor = grosores(original.parent, original)
    bloques_originales = original.get_text("dict")["blocks"]
    letras: Counter = Counter()
    for b in bloques_originales:
        for ln in b.get("lines", []):
            for s in ln["spans"]:
                letras[re.sub(r"^[A-Z]{6}\+", "", s["font"])] += len(s["text"].strip())
    cuerpo = letras.most_common(1)[0][0] if letras else ""
    grosor_cuerpo = grosor.get(cuerpo, 0.0)
    visible = TextoVisible(original)
    planes = []
    for lineas in corrections._parrafos(pagina):
        spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
        if any(abs(ln["dir"][1]) > 0.01 for ln in lineas) or not _reescribible(spans):
            continue
        caja = corrections._caja(lineas)
        orig = _original_en(bloques_originales, caja, grosor, grosor_cuerpo)
        if not orig.fuente or orig.fuente.startswith(("Noto", "NotoS")):
            continue
        html_original = layout._html_parrafo(lineas, set())
        html_texto = poner_entrada_en_negrita(html_original, orig.entrada)
        familia = de_plan(plan, orig.fuente, corrections.texto_plano(html_texto), _estilos_html(html_texto), del_pdf, sistema)
        encogido = orig.tamano and statistics.median(s["size"] for s in spans) < orig.tamano * ENCOGIDO
        # Lo que estaba oculto en el original (tapado o del color del fondo) no se toca: encima se vería.
        if (familia is not None or html_texto != html_original or encogido) and visible(caja):
            planes.append((lineas, caja, html_texto, familia, orig.tamano, orig.centrado, orig.una_linea and len(lineas) == 1))
    return _reescribir(pagina, planes, carpeta, [pymupdf.Rect(r) for r in reservadas or []])


# BabelDOC encoge la letra para que la traducción (más larga) quepa en el hueco del original, aunque haya
# sitio libre debajo. Si la dejó por debajo de esta parte del tamaño original, el párrafo se vuelve a
# componer a su tamaño, creciendo hacia abajo.
ENCOGIDO = 0.95
REDUCCION_MINIMA = 0.8  # como mucho se reduce al 80 % del original (o al tamaño de BabelDOC si era menor)


def _reescribir(pagina: pymupdf.Page, planes: list, carpeta: Path, reservadas: list[pymupdf.Rect] | None = None) -> int:
    """Reescribe todos los párrafos de `planes` de una vez: un borrado y una capa por carpeta de fuentes
    (párrafo a párrafo, una página costaba segundos). Cada párrafo conserva tamaño, color y alineación;
    puede crecer hacia el hueco libre de debajo y, si no cabe, reducir la letra hasta el 80 %."""
    from .. import corrections

    if not planes:
        return 0
    propias = {id(ln) for lineas, *_r in planes for ln in lineas}
    otras = [pymupdf.Rect(ln["bbox"]) for b in layout._lineas(pagina) for ln in b if id(ln) not in propias]
    otras += [pymupdf.Rect(im["bbox"]) for im in pagina.get_image_info()]
    otras += reservadas or []
    dibujos = [d["rect"] for d in pagina.get_drawings() if d["rect"].width > 2 and d["rect"].height > 2]
    listos: dict[Path | None, list[tuple[pymupdf.Rect, str]]] = {}
    borrar = []
    for lineas, caja, html_texto, familia, tamano_original, centrado, una_linea in planes:
        spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
        if familia is None:  # sin fuente del original: en Noto, la misma letra (con o sin remates) de BabelDOC
            sans = sum(len(s["chars"]) for s in spans if "sans" in s["font"].lower()) * 2 > sum(len(s["chars"]) for s in spans)
            carpeta_fuentes, reglas = layout._fuentes_noto("Sans" if sans else "Serif")
            if not reglas:
                continue  # sin Noto a mano se escribiría en otra letra: mejor dejarlo como está
        else:
            carpeta_fuentes, reglas = carpeta, css(familia, carpeta)
        tamano_babeldoc = statistics.median(s["size"] for s in spans)
        # Se empieza por el tamaño del original (BabelDOC suele dejarlo encogido) y se crece hacia abajo
        # si hay sitio libre; solo si ni así cabe se reduce, sin bajar del tamaño al que lo dejó BabelDOC.
        tamano = max(tamano_babeldoc, tamano_original or 0.0)
        minimo = min(tamano_babeldoc, tamano * REDUCCION_MINIMA)
        color = statistics.mode(s["color"] for s in spans)
        alineacion = corrections._alineacion(lineas, caja, tamano_babeldoc)
        if centrado is not None:  # BabelDOC lo deja a la izquierda: se centra en el ancho del original
            alineacion = "center"
            caja = pymupdf.Rect(min(caja.x0, centrado.x0), caja.y0, max(caja.x1, centrado.x1), caja.y1)
        obstaculos = otras + [d for d in dibujos if not d.contains(caja)]
        abajo = layout._hueco_debajo(pagina, caja, obstaculos)
        crecer = max(tamano * 3, caja.height * 0.6)
        destino = pymupdf.Rect(caja.x0, caja.y0, caja.x1 + 0.5, max(caja.y1 + 1, min(abajo, caja.y1 + crecer)))
        if una_linea:
            # Un título de una línea (en una cinta, un rótulo) sigue en una línea: si creciera hacia abajo se
            # saldría de su cinta. Se reduce la letra hasta que quepa; si ni así, se queda como estaba.
            centro = (caja.y0 + caja.y1) / 2  # sitio para una línea al tamaño del original, no para dos
            destino = pymupdf.Rect(caja.x0, centro - tamano * 0.65, caja.x1 + 0.5, centro + tamano * 0.65)
        t = tamano
        while not layout.cabe(layout.html_parrafo(html_texto, t, color, reglas, alineacion=alineacion), [destino], carpeta_fuentes):
            t -= 0.25
            if t < minimo - 0.01:
                break
        else:
            listos.setdefault(carpeta_fuentes, []).append((destino, layout.html_parrafo(html_texto, t, color, reglas, alineacion=alineacion)))
            borrar.extend(lineas)
    if not borrar:
        return 0
    for ln in borrar:
        r = pymupdf.Rect(ln["bbox"])
        margen = r.height * 0.25
        pagina.add_redact_annot(pymupdf.Rect(r.x0, r.y0 + margen, r.x1, r.y1 - margen))
    pagina.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    hechos = 0
    for carpeta_fuentes, parrafos_ in listos.items():
        memoria = io.BytesIO()
        escritor = pymupdf.DocumentWriter(memoria)
        dispositivo = escritor.begin_page(pagina.rect)
        for destino, html_final in parrafos_:
            historia = layout.crear_historia(html_final, carpeta_fuentes)
            historia.place(destino)
            historia.draw(dispositivo)
            hechos += 1
        escritor.end_page()
        escritor.close()
        with pymupdf.open("pdf", memoria.getvalue()) as capa:
            pagina.show_pdf_page(pagina.rect, capa, 0)
    return hechos


def respetar(mono: Path, original: Path, paginas: list[int], carpeta: Path, plan: dict[str, Familia | None] | None = None,
             reservadas: dict[int, list] | None = None) -> int:
    """Aplica `respetar_pagina` a `mono` (su página i es la `paginas[i]` del original), con las fuentes
    del `plan` del documento si lo hay. `reservadas`: {página del original: cajas que se componen después}."""
    total = 0
    with pymupdf.open(mono) as doc, pymupdf.open(original) as orig:
        del_pdf = extraer_del_pdf(orig, paginas, carpeta / "pdf")
        sistema = indice_sistema()
        for i, n in enumerate(paginas):
            if i < doc.page_count and 1 <= n <= orig.page_count:
                total += respetar_pagina(doc[i], orig[n - 1], del_pdf, sistema, carpeta, plan, (reservadas or {}).get(n))
        if total:
            temporal = mono.with_name(mono.name + ".fonts.tmp")
            doc.save(temporal, garbage=4, deflate=True)
    if total:
        temporal.replace(mono)
        log.info("Párrafos reescritos con la fuente del original: %d.", total)
    return total


def resumen(original: Path, paginas: list[int]) -> list[tuple[str, int]]:
    """Fuentes del original por número de letras (para el registro)."""
    cuenta: Counter = Counter()
    with pymupdf.open(original) as doc:
        for n in paginas[:30]:
            if 1 <= n <= doc.page_count:
                for b in doc[n - 1].get_text("dict")["blocks"]:
                    for ln in b.get("lines", []):
                        for s in ln["spans"]:
                            cuenta[re.sub(r"^[A-Z]{6}\+", "", s["font"])] += len(s["text"].strip())
    return cuenta.most_common(8)

