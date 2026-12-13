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
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from . import layout

log = logging.getLogger(__name__)

ESTILOS = ("regular", "bold", "italic", "bolditalic")
_PALABRAS_ESTILO = {"bold", "italic", "oblique", "regular", "semibold", "demibold", "demi", "black", "heavy",
                    "light", "medium", "condensed", "narrow", "extended", "book"}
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
        base = nombre.split("-", 1)[0]
    elif "," in nombre:
        base = nombre.split(",", 1)[0]
    else:
        palabras = nombre.split()
        # «P052 Roman»: «Roman» es el estilo si es la última palabra (no en «Times New Roman»; y en
        # «Nimbus Roman Regular» el estilo es «Regular» y «Roman» forma parte de la familia).
        if len(palabras) > 1 and palabras[-1].lower() == "roman" and palabras[-2].lower() != "new":
            palabras.pop()
        while len(palabras) > 1 and palabras[-1].lower() in _PALABRAS_ESTILO:
            palabras.pop()
        base = "".join(palabras)
    anterior = None
    while anterior != base and len(base) > 3:
        anterior = base
        base = _SUFIJO_PEGADO.sub("", base) or anterior
    return re.sub(r"[^a-z0-9]", "", base.lower())


def estilo_de(nombre: str, negrita: bool, cursiva: bool) -> str:
    n = nombre.lower()
    negrita = negrita or any(p in n for p in ("bold", "black", "heavy", "semibold", "demi"))
    cursiva = cursiva or any(p in n for p in ("italic", "oblique")) or n.endswith("-it")
    return ("bold" if negrita else "") + ("italic" if cursiva else "") or "regular"


@dataclass
class Familia:
    nombre: str
    archivos: dict[str, Path] = field(default_factory=dict)  # estilo → archivo

    def tiene(self, texto: str, estilos: set[str]) -> bool:
        """¿Tienen sus archivos todas las letras de `texto` (en los estilos que usa el párrafo)?"""
        for e in estilos | {"regular"}:
            ruta = self.archivos.get(e) or self.archivos.get("regular")
            if ruta is None or not _cubre(str(ruta), texto):
                return False
        return True


@functools.lru_cache(maxsize=256)
def _fuente(ruta: str) -> pymupdf.Font | None:
    try:
        return pymupdf.Font(fontfile=ruta)
    except Exception:  # noqa: BLE001
        return None


def _cubre(ruta: str, texto: str) -> bool:
    fuente = _fuente(ruta)
    if fuente is None:
        return False
    return all(fuente.has_glyph(ord(c)) for c in set(texto) if not c.isspace())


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
            estilo = estilo_de(fuente.name, bool(fuente.is_bold), bool(fuente.is_italic))
            claves = {normalizar(fuente.name)}
            if "-" in ruta.stem:  # «P052-Roman.otf», «LiberationSerif-Bold.ttf»: también por el nombre del archivo
                claves.add(normalizar(ruta.stem))
            for clave in claves:
                familias.setdefault(clave, Familia(fuente.name)).archivos.setdefault(estilo, ruta)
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
            familia = familias.setdefault(normalizar(limpio), Familia(limpio))
            familia.archivos.setdefault(estilo_de(limpio, False, False), ruta)
    return familias


# ─── Elección ─────────────────────────────────────────────────────────────────────────────────
def candidatas(nombre_original: str, del_pdf: dict[str, Familia], sistema: dict[str, Familia]) -> list[Familia]:
    """Familias a probar para un texto que en el original iba en `nombre_original`, de mejor a peor."""
    clave = normalizar(nombre_original)
    salida = []
    if clave in del_pdf:
        salida.append(del_pdf[clave])
    # «garamondpremier» → las de «garamond»: la clave conocida más larga con la que empieza.
    conocida = clave if clave in SIMILARES else max((k for k in SIMILARES if clave.startswith(k)), key=len, default=clave)
    for alternativa in [clave, *SIMILARES.get(conocida, [])]:
        if alternativa in sistema and sistema[alternativa] not in salida:
            salida.append(sistema[alternativa])
    return salida


def elegir(nombre_original: str, texto: str, estilos: set[str], del_pdf: dict[str, Familia],
           sistema: dict[str, Familia]) -> Familia | None:
    for familia in candidatas(nombre_original, del_pdf, sistema):
        if familia.tiene(texto, estilos):
            return familia
    return None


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


def _original_en(bloques: list[dict], caja: pymupdf.Rect, grosor: dict[str, float], grosor_cuerpo: float) -> Original:
    cuenta: Counter = Counter()
    spans = []
    for bloque in bloques:
        for ln in bloque.get("lines", []):
            if abs(ln["dir"][1]) > 0.01:
                continue
            for s in ln["spans"]:
                r = pymupdf.Rect(s["bbox"])
                if s["text"].strip() and caja.contains((r.tl + r.br) * 0.5):
                    cuenta[s["font"]] += len(s["text"].strip())
                    spans.append(s)
    entrada = ""
    for s in spans:  # en orden de lectura: el arranque son los primeros fragmentos en negrita
        if not es_negrita(s, grosor, grosor_cuerpo):
            break
        entrada += s["text"]
    entrada = entrada.strip()
    if not entrada or entrada[-1] not in ":." or len(entrada) > 120 or len(spans) < 2:
        entrada = ""
    return Original(cuenta.most_common(1)[0][0] if cuenta else None, entrada)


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


def respetar_pagina(pagina: pymupdf.Page, original: pymupdf.Page, del_pdf: dict[str, Familia],
                    sistema: dict[str, Familia], carpeta: Path) -> int:
    """Reescribe con la fuente del original los párrafos que BabelDOC dejó en Noto, y les devuelve el
    arranque en negrita si lo perdieron. Devuelve cuántos párrafos ha reescrito."""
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
        familia = elegir(orig.fuente, corrections.texto_plano(html_texto), _estilos_html(html_texto), del_pdf, sistema)
        if familia is not None or html_texto != html_original:
            planes.append((lineas, caja, html_texto, familia))
    return _reescribir(pagina, planes, carpeta)


def _reescribir(pagina: pymupdf.Page, planes: list, carpeta: Path) -> int:
    """Reescribe todos los párrafos de `planes` de una vez: un borrado y una capa por carpeta de fuentes
    (párrafo a párrafo, una página costaba segundos). Cada párrafo conserva tamaño, color y alineación;
    puede crecer hacia el hueco libre de debajo y, si no cabe, reducir la letra hasta el 80 %."""
    from .. import corrections

    if not planes:
        return 0
    propias = {id(ln) for lineas, *_r in planes for ln in lineas}
    otras = [pymupdf.Rect(ln["bbox"]) for b in layout._lineas(pagina) for ln in b if id(ln) not in propias]
    otras += [pymupdf.Rect(im["bbox"]) for im in pagina.get_image_info()]
    dibujos = [d["rect"] for d in pagina.get_drawings() if d["rect"].width > 2 and d["rect"].height > 2]
    listos: dict[Path | None, list[tuple[pymupdf.Rect, str]]] = {}
    borrar = []
    for lineas, caja, html_texto, familia in planes:
        if familia is None:  # sin fuente parecida: solo se recupera la negrita, en Noto
            carpeta_fuentes, reglas = layout._fuentes_noto("Serif")
        else:
            carpeta_fuentes, reglas = carpeta, css(familia, carpeta)
        spans = [s for ln in lineas for s in ln["spans"] if s["chars"]]
        tamano = statistics.median(s["size"] for s in spans)
        color = statistics.mode(s["color"] for s in spans)
        alineacion = corrections._alineacion(lineas, caja, tamano)
        obstaculos = otras + [d for d in dibujos if not d.contains(caja)]
        abajo = layout._hueco_debajo(pagina, caja, obstaculos)
        destino = pymupdf.Rect(caja.x0, caja.y0, caja.x1 + 0.5, max(caja.y1 + 1, min(abajo, caja.y1 + tamano * 3)))
        t = tamano
        while not layout.cabe(layout.html_parrafo(html_texto, t, color, reglas, alineacion=alineacion), [destino], carpeta_fuentes):
            t -= 0.25
            if t < tamano * 0.8:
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


def respetar(mono: Path, original: Path, paginas: list[int], carpeta: Path) -> int:
    """Aplica `respetar_pagina` a `mono` (su página i es la `paginas[i]` del original)."""
    total = 0
    with pymupdf.open(mono) as doc, pymupdf.open(original) as orig:
        del_pdf = extraer_del_pdf(orig, paginas, carpeta / "pdf")
        sistema = indice_sistema()
        for i, n in enumerate(paginas):
            if i < doc.page_count and 1 <= n <= orig.page_count:
                total += respetar_pagina(doc[i], orig[n - 1], del_pdf, sistema, carpeta)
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

