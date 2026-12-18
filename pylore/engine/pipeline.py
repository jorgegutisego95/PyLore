"""Motor de traducción basado en BabelDOC.

- Se crea una vez por proceso: el modelo de maquetación (ONNX) y los recursos se cargan en
  `preparar()` y se reutilizan para todos los PDF de la cola.
- Cada PDF se traduce por TRAMOS de páginas (`Ajustes.paginas_por_tramo`). Cada tramo terminado se
  guarda en la carpeta del trabajo: si el programa se cierra o se agota la cuota, al reanudar se
  saltan los tramos hechos; y tras cada tramo se actualiza un PDF parcial para la vista previa.
- El traductor recibe la cadena de modelos (principal + respaldo) de los ajustes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from .. import config, glossary, i18n, pdftools, prompt, system
from ..i18n import N_, tr
from ..providers import ErrorCredenciales, ErrorCuotaAgotada, ErrorProveedor, crear_cliente, modelo_ligero, obtener_proveedor
from . import dropcaps, figures, fonts, iconos, layout, lists, rescue, scanned, tables
from .llm import ErrorSaturacion, TraduccionCancelada, TraductorRolLLM

log = logging.getLogger(__name__)

ETAPAS = {
    "Parse PDF and Create Intermediate Representation": N_("Leyendo el PDF"),
    "DetectScannedFile": N_("Comprobando si es escaneado"),
    "Parse Page Layout": N_("Analizando la maquetación"),
    "Parse Paragraphs": N_("Detectando párrafos"),
    "Parse Formulas and Styles": N_("Detectando estilos y fórmulas"),
    "Remove Char Descent": N_("Preparando texto"),
    "Automatic Term Extraction": N_("Extrayendo terminología"),
    "Translate Paragraphs": N_("Traduciendo párrafos"),
    "Typesetting": N_("Componiendo las páginas"),
    "Add Fonts": N_("Añadiendo fuentes"),
    "Generate drawing instructions": N_("Dibujando las páginas"),
    "Subset font": N_("Optimizando fuentes"),
    "Save PDF": N_("Guardando el PDF"),
}


class ErrorTraduccion(Exception):
    """Error con mensaje apto para el usuario (`mensaje_usuario`)."""

    def __init__(self, mensaje_usuario: str, detalle: str = "") -> None:
        super().__init__(detalle or mensaje_usuario)
        self.mensaje_usuario = mensaje_usuario


class ErrorCuota(ErrorTraduccion):
    """Se agotó la cuota de todos los modelos de la cadena. Lo hecho queda guardado."""

    def __init__(self, mensaje_usuario: str, detalle: str = "", espera: float | None = None, permanente: bool = False) -> None:
        super().__init__(mensaje_usuario, detalle)
        self.espera = espera
        self.permanente = permanente


class ErrorSaturado(ErrorCuota):
    """El servicio lleva un buen rato saturado (no es la cuota): el trabajo se pausa y sigue solo."""

    ESPERA = 15 * 60
    saturado = True

    def __init__(self, mensaje_usuario: str, detalle: str = "") -> None:
        super().__init__(mensaje_usuario, detalle, espera=self.ESPERA, permanente=False)


class Cancelado(Exception):
    pass


def error_de_trabajo(exc: ErrorProveedor) -> ErrorTraduccion:
    """El error del proveedor que ha parado la traducción, como lo entiende la cola: la saturación y la
    cuota agotada pausan el trabajo (sigue solo más tarde); los demás lo paran con su explicación."""
    if isinstance(exc, ErrorSaturacion):
        return ErrorSaturado(exc.mensaje_usuario, str(exc))
    if isinstance(exc, ErrorCuotaAgotada):
        return ErrorCuota(exc.mensaje_usuario, str(exc), exc.espera_sugerida, exc.permanente)
    return ErrorTraduccion(exc.mensaje_usuario, str(exc))


@dataclass
class OpcionesTraduccion:
    lang_in: str = "auto"
    lang_out: str = i18n.DESTINO_POR_DEFECTO
    paginas: str | None = None
    salida: str = "ambas"  # "mono" | "bilingue" | "ambas"
    usar_glosario: bool = True
    ocr: str = "auto"  # "auto": si se detecta escaneado; "si": forzar; "no": nunca
    forzar: bool = False
    ignorar_cache: bool = False
    glosario_personalizado: Path | None = None
    # Bilingüe: páginas alternas (original, traducción, original…) en vez de lado a lado, y con la
    # traducción delante del original.
    bilingue_alterno: bool = False
    traduccion_primero: bool = False
    # Modelo con el que empezar (p. ej. uno más potente al retraducir una página): {"proveedor",
    # "modelo", "nivel"}. Los de la cadena de Ajustes quedan detrás como respaldo.
    modelo_preferido: dict | None = None
    # «Retraducir lo seleccionado»: la parte de la traducción anterior que el usuario marcó como mal y
    # sus indicaciones para la IA («la tabla no se ve bien porque…»). Se añaden a las instrucciones.
    fragmento: str | None = None
    indicaciones: str | None = None


@dataclass
class Progreso:
    etapa: str
    porcentaje: float  # global 0-100
    etapa_actual: int = 0
    etapa_total: int = 0
    mensaje: str = ""
    tramo: int = 0  # base 1
    tramos: int = 0
    paginas_hechas: list[int] | None = None  # páginas originales ya traducidas (para la vista previa)
    paginas_total: int = 0
    modelo: str = ""
    parcial: str | None = None  # PDF parcial actualizado
    cambio_modelo: str = ""  # aviso de cambio a un modelo de respaldo (se guarda en los avisos del trabajo)
    espera: str | None = None  # por qué no se avanza ahora mismo; "" lo quita y None no cambia nada
    metricas: dict | None = None  # peticiones y tokens de esta ejecución, en directo
    # Se envía una vez, al crear el traductor: función que pasa ya al modelo de respaldo de Ajustes.
    cambiar_modelo: Callable[[], str] | None = None


@dataclass
class ResultadoTraduccion:
    pdf_original: Path
    mono: Path | None = None
    bilingue: Path | None = None
    omitido: bool = False
    segundos: float = 0.0
    paginas_traducidas: int = 0
    idioma_origen: str = ""
    ocr_aplicado: bool = False
    metricas: dict = field(default_factory=dict)
    verificacion: pdftools.InformeVerificacion | None = None
    cambios_de_modelo: list[str] = field(default_factory=list)
    # Términos que BabelDOC extrajo y tradujo (con «Extraer terminología» activado), para ofrecerlos
    # al glosario: [{"original": …, "traduccion": …}], sin los que ya están en él.
    terminos: list[dict] = field(default_factory=list)


MAXIMO_TERMINOS = 300
PASOS_PREPARACION = 4  # capitales, tablas, figuras e iconos: lo que se averigua del documento antes de traducir


def escaneadas_sin_traducir(escaneadas: list, cw: Path) -> dict[int, tuple[int, int]]:
    """Página escaneada → (párrafos sin traducir, párrafos reconocidos), solo las que tienen alguno."""
    ruta = cw / "scanned_translated.json"
    traducciones = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
    return {p.numero: (n, len(p.parrafos)) for p in escaneadas if (n := p.faltan(traducciones))}


def leer_terminos_extraidos(csvs: list[Path], conocidos: set[str]) -> list[dict]:
    """Términos de los CSV que guarda BabelDOC (`source,target,tgt_lng`), sin repetir y sin los que
    ya están en el glosario (`conocidos`, en minúsculas)."""
    import csv

    vistos, salida = set(conocidos), []
    for ruta in csvs:
        try:
            with ruta.open(encoding="utf-8-sig", newline="") as fh:
                for fila in csv.DictReader(fh):
                    original = (fila.get("source") or "").strip()
                    traduccion = (fila.get("target") or "").strip()
                    if not original or not traduccion or original.lower() in vistos or len(original) > 80:
                        continue
                    vistos.add(original.lower())
                    salida.append({"original": original, "traduccion": traduccion})
        except (OSError, csv.Error, UnicodeDecodeError):
            log.warning("No se pudo leer la terminología extraída de %s.", ruta.name)
    return salida[:MAXIMO_TERMINOS]


def rutas_salida(pdf: Path, paginas: str | None, lang_out: str = i18n.DESTINO_POR_DEFECTO) -> tuple[Path, Path]:
    carpeta = system.carpeta_salida_para(pdf)
    sufijo = ""
    if paginas and paginas.strip():
        sufijo = ".p" + paginas.replace(",", "_").replace(" ", "")
    idioma = i18n.sufijo_archivo(lang_out)
    return carpeta / f"{pdf.stem}{sufijo}{idioma}.pdf", carpeta / f"{pdf.stem}{sufijo}{idioma}-bilingue.pdf"


def salidas_existentes(pdf: Path, opciones: OpcionesTraduccion) -> list[Path]:
    """Traducciones ya hechas de este PDF con estas opciones (las que pide `salida` y son válidas)."""
    mono, dual = rutas_salida(pdf, opciones.paginas, opciones.lang_out)
    quiere = [mono] if opciones.salida == "mono" else [dual] if opciones.salida == "bilingue" else [mono, dual]
    return [r for r in quiere if pdftools.es_pdf_valido(r)]


def ya_traducido(pdf: Path, opciones: OpcionesTraduccion) -> bool:
    """¿Están ya todas las salidas que pide `opciones`? (Entonces el motor las reutiliza sin traducir.)"""
    mono, dual = rutas_salida(pdf, opciones.paginas, opciones.lang_out)
    quiere = [mono] if opciones.salida == "mono" else [dual] if opciones.salida == "bilingue" else [mono, dual]
    return all(pdftools.es_pdf_valido(r) for r in quiere)


def comprobar_firma(cw: Path, firma: str, elegidas: dict[str, str]) -> None:
    """Un trabajo reanudado solo reutiliza lo hecho si las opciones son las mismas (`firma`). Las fuentes
    elegidas no cambian la traducción, solo cómo se escribe: si cambian, se rehace el plan de fuentes,
    pero los tramos ya traducidos (y pagados) se conservan."""
    firma_ruta = cw / "signature.json"
    if firma_ruta.exists() and firma_ruta.read_text(encoding="utf-8") != firma:
        for f in [*cw.glob("chunk*.pdf"), *cw.glob("dropcaps*"), *cw.glob("tables*"), *cw.glob("figures*"), *cw.glob("scanned*"),
                  *cw.glob("fonts_done*"), *cw.glob("fonts_plan*"), *cw.glob("icons*")]:
            f.unlink(missing_ok=True)
    firma_ruta.write_text(firma, encoding="utf-8")
    firma_fuentes, ruta_firma_fuentes = json.dumps(elegidas, sort_keys=True), cw / "fonts_signature.json"
    if not ruta_firma_fuentes.exists() or ruta_firma_fuentes.read_text(encoding="utf-8") != firma_fuentes:
        (cw / "fonts_plan.json").unlink(missing_ok=True)
        ruta_firma_fuentes.write_text(firma_fuentes, encoding="utf-8")


def crear_cadena_clientes(ajustes: config.Ajustes, preferido: dict | None = None) -> list:
    """Clientes de la cadena principal + respaldo; se saltan los proveedores sin clave. Con `preferido`,
    ese modelo va primero y la cadena de Ajustes detrás, como respaldo."""
    clientes = []
    ligero = ""
    if ajustes.respaldo_ligero:
        try:
            ligero = modelo_ligero(ajustes.proveedor)
        except Exception:  # noqa: BLE001 - sin respaldo ligero si no se puede saber cuál es
            log.warning("No se pudo determinar el modelo ligero de %s.", ajustes.proveedor)
    cadena = ajustes.cadena(ligero)
    if preferido and preferido.get("proveedor") and preferido.get("modelo"):
        primero = {"proveedor": preferido["proveedor"], "modelo": preferido["modelo"],
                   "nivel": preferido.get("nivel") or config.NIVEL_POR_DEFECTO}
        cadena = [primero, *[e for e in cadena if (e["proveedor"], e["modelo"]) != (primero["proveedor"], primero["modelo"])]]
    for e in cadena:
        try:
            c = crear_cliente(e["proveedor"], e["modelo"], e["nivel"], ajustes.espera_maxima_peticion)
        except ErrorCredenciales:
            log.warning("Sin clave para %s: se salta «%s» de la cadena.", e["proveedor"], e["modelo"])
            continue
        except ValueError as exc:
            log.warning("Modelo de la cadena no válido (%s): %s", e, exc)
            continue
        c.etiqueta = f"{obtener_proveedor(e['proveedor']).info.nombre.split(' (')[0]} · {e['modelo']}"
        c.proveedor_id = e["proveedor"]
        clientes.append(c)
    return clientes


def indice_respaldo(clientes: list, ajustes: config.Ajustes) -> int | None:
    """Posición, en la cadena, del primer modelo de respaldo elegido en Ajustes (None si no hay ninguno)."""
    elegidos = {(e.get("proveedor"), e.get("modelo")) for e in ajustes.respaldo}
    for i, c in enumerate(clientes):
        if i and (getattr(c, "proveedor_id", None), c.modelo) in elegidos:
            return i
    return None


def zonas_sin_rescate(protegidas: dict[int, list], tablas: list, parrafos_iconos: list | None = None) -> dict[int, list]:
    """Zonas de cada página (base 1) que el rescate de párrafos sin traducir no toca: mapas y portadas
    (se dejan como el original) y tablas e índices (ya los compone PyLore: «rescatarlos» los volvería a
    escribir encima, tapando lo traducido)."""
    zonas = {n: [*v] for n, v in protegidas.items()}
    for t in [*tablas, *(parrafos_iconos or [])]:
        zonas.setdefault(t.pagina, []).append(list(t.caja))
    return zonas


class MotorBabelDOC:
    def __init__(self) -> None:
        self._modelo_maquetacion = None
        self._lock = threading.Lock()

    def preparar(self) -> None:
        """Descarga (la primera vez) y carga los recursos de BabelDOC. Idempotente."""
        with self._lock:
            if self._modelo_maquetacion is not None:
                return
            t0 = time.monotonic()
            import babeldoc.assets.assets
            import babeldoc.format.pdf.high_level as hl
            from babeldoc.docvision.doclayout import DocLayoutModel

            hl.init()
            babeldoc.assets.assets.warmup()
            self._modelo_maquetacion = DocLayoutModel.load_available()
            log.info("Motor BabelDOC preparado en %.1f s.", time.monotonic() - t0)

    @property
    def preparado(self) -> bool:
        return self._modelo_maquetacion is not None

    # ---------------------------------------------------------------------------------
    def traducir(
        self,
        pdf: Path,
        opciones: OpcionesTraduccion,
        ajustes: config.Ajustes,
        al_progresar: Callable[[Progreso], None] | None = None,
        parar: threading.Event | None = None,
        carpeta_trabajo: Path | None = None,
    ) -> ResultadoTraduccion:
        parar = parar or threading.Event()
        aviso = al_progresar or (lambda _p: None)
        pdf = pdf.resolve()
        resultado = ResultadoTraduccion(pdf_original=pdf)

        if not pdftools.es_pdf_valido(pdf):
            raise ErrorTraduccion(N_("El archivo no es un PDF válido o está protegido con contraseña."))
        total = pdftools.numero_paginas(pdf)
        try:
            paginas = pdftools.analizar_paginas(opciones.paginas, total)
        except ValueError as exc:
            raise ErrorTraduccion(str(exc)) from exc
        resultado.paginas_traducidas = len(paginas)

        destino_mono, destino_dual = rutas_salida(pdf, opciones.paginas, opciones.lang_out)
        quiere_mono = opciones.salida in ("mono", "ambas")
        quiere_dual = opciones.salida in ("bilingue", "ambas")
        ya_hecho = (not quiere_mono or pdftools.es_pdf_valido(destino_mono)) and (
            not quiere_dual or pdftools.es_pdf_valido(destino_dual)
        )
        if ya_hecho and not opciones.forzar:
            log.info("Ya traducido, se omite: %s", pdf.name)
            resultado.omitido = True
            resultado.mono = destino_mono if quiere_mono else None
            resultado.bilingue = destino_dual if quiere_dual else None
            if resultado.mono:
                resultado.verificacion = pdftools.verificar(pdf, resultado.mono, paginas, opciones.lang_in, opciones.lang_out)
            return resultado

        aviso(Progreso(N_("Preparando el motor"), 1, mensaje="" if self.preparado else N_("La primera vez descarga ~300 MB de modelos.")))
        self.preparar()
        t0 = time.monotonic()

        lang_in = opciones.lang_in
        if lang_in == "auto":
            lang_in = pdftools.detectar_idioma(pdftools.texto_muestra(pdf, paginas))
            log.info("Idioma de origen detectado: %s", lang_in)
        resultado.idioma_origen = lang_in
        if i18n.mismo_idioma(lang_in, opciones.lang_out):
            log.warning("El texto parece estar ya en el idioma de destino (%s); se traducirá igualmente.", opciones.lang_out)

        temporal_trabajo = carpeta_trabajo is None
        cw = carpeta_trabajo or Path(tempfile.mkdtemp(prefix="pylore_", dir=system.carpeta_datos()))
        cw.mkdir(parents=True, exist_ok=True)
        # Un trabajo reanudado solo reutiliza tramos si las opciones son las mismas.
        firma = json.dumps({"paginas": paginas, "tramo": ajustes.paginas_por_tramo, "salida": opciones.salida,
                            "lang": lang_in, "destino": opciones.lang_out, "glosario": opciones.usar_glosario, "ocr": opciones.ocr,
                            "fragmento": opciones.fragmento, "indicaciones": opciones.indicaciones}, sort_keys=True)
        elegidas = dict(ajustes.fuentes_elegidas or {})
        comprobar_firma(cw, firma, elegidas)

        exito = False
        traductor: TraductorRolLLM | None = None
        try:
            # --- Páginas escaneadas: OCR propio, una vez (se reutiliza al reanudar). BabelDOC nunca
            # trabaja en su modo OCR: quitaba las negritas de todo el documento y ponía recuadros blancos.
            pdf_a_traducir = pdf
            escaneadas: list = []
            info_escaneadas = cw / "scanned.json"
            if opciones.ocr != "no":
                cargadas = scanned.cargar(info_escaneadas) if info_escaneadas.exists() else None
                if cargadas is not None:
                    escaneadas = cargadas
                else:
                    candidatas = scanned.candidatas(pdf, paginas)
                    if candidatas:
                        aviso(Progreso(N_("Reconociendo texto (OCR)"), 2, mensaje=N_("La primera vez puede tardar unos minutos.")))
                        try:
                            escaneadas = scanned.analizar(
                                pdf, candidatas, pdftools._obtener_motor_ocr(), parar=parar,
                                al_pagina=lambda i, n: aviso(Progreso(N_("Reconociendo texto (OCR)"), 2, i, n)))
                        except InterruptedError as exc:
                            raise Cancelado() from exc
                        except Exception as exc:  # noqa: BLE001 - modelos sin descargar, memoria, imagen rara…
                            log.exception("Falló el OCR de %s", pdf.name)
                            raise ErrorTraduccion(N_("No se pudo reconocer el texto de las páginas escaneadas (OCR). La primera "
                                                     "vez necesita conexión para descargar sus modelos; los detalles están en el "
                                                     "registro técnico.")) from exc
                    scanned.guardar(escaneadas, info_escaneadas)
            resultado.ocr_aplicado = bool(escaneadas)

            def preparando(numero: int, que: str) -> None:
                """Lo que PyLore averigua del documento antes de traducir: sin aviso, la pantalla se quedaba
                con el del OCR durante minutos."""
                aviso(Progreso(N_("Preparando el documento"), 3, numero, PASOS_PREPARACION, mensaje=que))

            # --- Capitales decorativas: párrafo normal para BabelDOC; se restauran tras cada tramo ---
            lista_capitales: list[dropcaps.Capital] = []
            pdf_capitales, info_capitales = cw / "dropcaps.pdf", cw / "dropcaps.json"
            if info_capitales.exists() and pdftools.es_pdf_valido(pdf_capitales):
                lista_capitales = dropcaps.cargar(info_capitales)
            elif not info_capitales.exists():
                preparando(1, N_("Buscando las letras capitales"))
                try:
                    lista_capitales = dropcaps.preparar(pdf_a_traducir, pdf_capitales, paginas, cw)
                except Exception:  # noqa: BLE001 - sin este paso se traduce como antes
                    log.exception("No se pudieron preparar las capitales; se traduce sin conservarlas.")
                    lista_capitales = []
                dropcaps.guardar(lista_capitales, info_capitales)
            if lista_capitales and pdftools.es_pdf_valido(pdf_capitales):
                pdf_a_traducir = pdf_capitales

            # --- Tablas con filetes horizontales: BabelDOC las funde; PyLore las traduce por celdas ---
            lista_tablas: list[tables.Tabla] = []
            pdf_tablas, info_tablas = cw / "tables.pdf", cw / "tables.json"
            if info_tablas.exists() and pdftools.es_pdf_valido(pdf_tablas):
                lista_tablas = tables.cargar(info_tablas)
            elif not info_tablas.exists():
                preparando(2, N_("Buscando las tablas"))
                try:
                    lista_tablas = tables.preparar(pdf_a_traducir, pdf_tablas, paginas, carpeta_iconos=cw / "icons")
                except Exception:  # noqa: BLE001 - sin este paso se traduce como antes
                    log.exception("No se pudieron preparar las tablas; se traducen como texto normal.")
                    lista_tablas = []
                tables.guardar(lista_tablas, info_tablas)
            if lista_tablas and pdftools.es_pdf_valido(pdf_tablas):
                pdf_a_traducir = pdf_tablas

            # --- Mapas, portadas e ilustraciones: su texto se queda como en el original ---
            protegidas: dict[int, list] = {}
            pdf_figuras, info_figuras = cw / "figures.pdf", cw / "figures.json"
            if info_figuras.exists():
                protegidas = figures.cargar(info_figuras)
            else:
                preparando(3, N_("Buscando mapas, portadas e ilustraciones"))
                try:
                    protegidas = figures.preparar(pdf_a_traducir, pdf_figuras, paginas, original=pdf)
                except Exception:  # noqa: BLE001 - sin este paso se traduce todo, como antes
                    log.exception("No se pudo preparar el texto de mapas y portadas; se traduce todo.")
                    protegidas = {}
                figures.guardar(protegidas, info_figuras)
            if protegidas and pdftools.es_pdf_valido(pdf_figuras):
                pdf_a_traducir = pdf_figuras
            else:
                protegidas = {}

            # --- Iconos dentro del texto: PyLore compone esos párrafos con el icono en su sitio ---
            lista_iconos: list[iconos.Parrafo] = []
            pdf_iconos, info_iconos = cw / "icons.pdf", cw / "icons.json"
            if info_iconos.exists():
                lista_iconos = iconos.cargar(info_iconos)
            else:
                preparando(4, N_("Buscando los párrafos con iconos"))
                try:
                    ocupadas = zonas_sin_rescate(protegidas, lista_tablas)
                    lista_iconos = iconos.preparar(pdf_a_traducir, pdf, pdf_iconos, paginas, cw / "icons", ocupadas)
                except Exception:  # noqa: BLE001 - sin este paso los iconos se quedan donde estaban, como antes
                    log.exception("No se pudieron preparar los párrafos con iconos; se traducen como texto normal.")
                    lista_iconos = []
                iconos.guardar(lista_iconos, info_iconos)
            if lista_iconos and pdftools.es_pdf_valido(pdf_iconos):
                pdf_a_traducir = pdf_iconos
            else:
                lista_iconos = []

            # --- Traductor con la cadena de modelos ---
            clientes = crear_cadena_clientes(ajustes, opciones.modelo_preferido)
            if not clientes:
                raise ErrorTraduccion(
                    N_("No hay ningún proveedor de IA con clave. Añade una clave en Ajustes → Proveedores de IA.")
                )
            estado = {"modelo": TraductorRolLLM.etiqueta(clientes[0]), "cambio": ""}
            ultimo = Progreso(N_("Preparando el motor"), 3)  # lo último enseñado, para repetirlo con novedades

            def emitir(p: Progreso) -> None:
                nonlocal ultimo
                ultimo = p
                aviso(p)

            def repetir(**novedades) -> None:
                aviso(replace(ultimo, modelo=estado["modelo"], metricas=traductor.metricas_completas(), **novedades))

            def al_cambiar(texto: str) -> None:
                estado["modelo"] = traductor.modelo_actual
                estado["cambio"] = texto
                repetir(cambio_modelo=texto, espera="")

            traductor = TraductorRolLLM(
                clientes,
                prompt.construir_prompt_sistema(lang_in, opciones.lang_out, fragmento=opciones.fragmento, indicaciones=opciones.indicaciones),
                lang_in=lang_in,
                lang_out=opciones.lang_out,
                rpm=ajustes.peticiones_por_minuto,
                ignore_cache=opciones.ignorar_cache,
                parar=parar,
                al_cambiar_modelo=al_cambiar,
                lotes_por_peticion=ajustes.lotes_por_peticion,
                concurrencia=ajustes.concurrencia,
                al_esperar=lambda texto: repetir(espera=texto),
                indice_respaldo=indice_respaldo(clientes, ajustes),
            )
            aviso(replace(ultimo, cambiar_modelo=traductor.cambiar_al_respaldo))
            objeto_glosario = None
            if opciones.usar_glosario:
                entradas = glossary.cargar_glosario(glossary.rutas_glosario_para(pdf, opciones.glosario_personalizado))
                utiles = glossary.para_destino(entradas, opciones.lang_out)
                if entradas:
                    log.info("Glosario: %d términos para %s (de %d en total).", len(utiles), opciones.lang_out, len(entradas))
                objeto_glosario = glossary.a_glosario_babeldoc(entradas, opciones.lang_out)
                traductor.terminos = [(e.original, e.traduccion) for e in utiles]

            # --- Una fuente por familia del original para todo el documento ---
            plan_fuentes = self._plan_fuentes(pdf, paginas, opciones.lang_out, elegidas, cw)

            # --- Tramos ---
            tramos = layout.dividir_en_tramos(paginas, ajustes.paginas_por_tramo)
            traducidas: dict[int, tuple[Path, int]] = {}
            parcial = cw / "partial.pdf"

            def ruta_tramo(k: int, tipo: str) -> Path:
                return cw / f"chunk{k:04d}-{tipo}.pdf"

            for k, tramo in enumerate(tramos):
                if parar.is_set():
                    raise Cancelado()
                mono_k = ruta_tramo(k, "mono")

                def paso(etapa: str, actual: int = 0, total: int = 0, k=k, tramo=tramo) -> None:
                    """Lo que PyLore hace por su cuenta, fuera del motor: sin esto la pantalla se quedaba en el
                    último paso de BabelDOC durante minutos y parecía colgada."""
                    emitir(Progreso(
                        etapa, ultimo.porcentaje, actual, total, cambio_modelo=estado["cambio"], espera="", tramo=k + 1, tramos=len(tramos),
                        paginas_hechas=sorted(traducidas), paginas_total=len(paginas), modelo=estado["modelo"],
                        metricas=traductor.metricas_completas(),
                    ))

                def hay(lista: list, tramo=tramo) -> bool:
                    return any(x.pagina in tramo for x in lista)

                # El mono siempre hace falta: es el traducido, la vista previa y la mitad del bilingüe.
                hecho = pdftools.es_pdf_valido(mono_k)
                if hecho:
                    log.info("Tramo %d/%d ya traducido (reanudación).", k + 1, len(tramos))
                else:
                    def aviso_tramo(etapa: str, pct: float, actual: int, total_etapa: int, k=k, tramo=tramo) -> None:
                        emitir(Progreso(
                            etapa, 3 + (k + pct / 100) / len(tramos) * 94, actual, total_etapa,
                            cambio_modelo=estado["cambio"], tramo=k + 1, tramos=len(tramos),
                            paginas_hechas=sorted(traducidas), paginas_total=len(paginas), modelo=estado["modelo"],
                            metricas=traductor.metricas_completas(),
                        ))

                    self._ejecutar_babeldoc(
                        pdf_a_traducir, cw, k, tramo, lang_in, opciones, ajustes, traductor, objeto_glosario,
                        aviso_tramo, parar,
                    )
                paso(N_("Ajustando la maquetación"))
                hechas_figuras = cw / "figures_done.json"
                ya_figuras = set(json.loads(hechas_figuras.read_text(encoding="utf-8"))) if hechas_figuras.exists() else set()
                if protegidas and k not in ya_figuras:
                    try:
                        figures.restaurar(mono_k, pdf, tramo, protegidas)
                    except Exception:  # noqa: BLE001
                        log.exception("No se pudo restaurar el texto de mapas y portadas.")
                    hechas_figuras.write_text(json.dumps(sorted(ya_figuras | {k})), encoding="utf-8")
                try:
                    # Párrafos con palabras partidas a mitad: se recomponen enteros; los que no caben
                    # ni así se quedan como estaban, con el guion que falta.
                    layout.recomponer(mono_k)
                    layout.reparar(mono_k)
                except Exception:  # noqa: BLE001 - un párrafo mal partido no debe parar la traducción
                    log.exception("No se pudieron reparar las palabras partidas.")
                try:
                    lists.separar(mono_k, pdf, tramo)  # «1: … 2: … 3: …» en un párrafo → una por línea
                except Exception:  # noqa: BLE001
                    log.exception("No se pudieron separar las listas numeradas.")
                hechas_fuentes = cw / "fonts_done.json"
                ya_fuentes = set(json.loads(hechas_fuentes.read_text(encoding="utf-8"))) if hechas_fuentes.exists() else set()
                if k not in ya_fuentes:
                    try:
                        # La fuente del original (o la más parecida del equipo) y las negritas de arranque.
                        # Las tablas y los párrafos con iconos se escriben después: su hueco no está libre.
                        reservadas: dict[int, list] = {}
                        for t in [*lista_tablas, *(lista_iconos or [])]:
                            reservadas.setdefault(t.pagina, []).append(list(t.caja))
                        fonts.respetar(mono_k, pdf, tramo, cw / "fonts", plan_fuentes, reservadas)
                    except Exception:  # noqa: BLE001 - sin este paso el texto se queda en Noto, como antes
                        log.exception("No se pudieron aplicar las fuentes del original.")
                    hechas_fuentes.write_text(json.dumps(sorted(ya_fuentes | {k})), encoding="utf-8")
                if hay(lista_capitales):
                    paso(N_("Componiendo las capitales"))
                if lista_capitales:
                    self._componer_capitales(mono_k, tramo, lista_capitales, cw, traductor, opciones)
                if hay(lista_tablas):
                    paso(N_("Traduciendo las tablas"))
                if lista_tablas:
                    self._componer_tablas(mono_k, pdf, tramo, lista_tablas, cw, traductor, opciones, plan_fuentes)
                if hay(lista_iconos or []):
                    paso(N_("Traduciendo los párrafos con iconos"))
                if lista_iconos:
                    self._componer_iconos(mono_k, pdf, tramo, lista_iconos, cw, traductor, opciones, plan_fuentes)
                if not i18n.mismo_idioma(lang_in, opciones.lang_out):
                    paso(N_("Repasando los párrafos sin traducir"))
                    self._rescatar(mono_k, pdf, tramo, traductor, opciones, zonas_sin_rescate(protegidas, lista_tablas, lista_iconos))
                if (n_escaneadas := sum(p.numero in tramo for p in escaneadas)):
                    paso(tr("Traduciendo las páginas escaneadas del tramo ({n})", n=n_escaneadas))
                if escaneadas:
                    self._traducir_escaneadas(
                        mono_k, pdf, tramo, escaneadas, cw, traductor, opciones,
                        al_pagina=lambda i, n: paso(N_("Rehaciendo las páginas escaneadas"), i, n))
                with pymupdf.open(mono_k) as d:
                    n_mono = d.page_count
                for i, p in enumerate(tramo[:n_mono]):
                    traducidas[p] = (mono_k, i)
                layout.componer_mono(pdf, traducidas, parcial)
                emitir(Progreso(
                    tr("Tramo {k} de {n} terminado", k=k + 1, n=len(tramos)), 3 + (k + 1) / len(tramos) * 94,
                    espera="", cambio_modelo=estado["cambio"], tramo=k + 1, tramos=len(tramos), paginas_hechas=sorted(traducidas),
                    paginas_total=len(paginas), modelo=estado["modelo"], parcial=str(parcial),
                    metricas=traductor.metricas_completas(),
                ))

            # --- Resultado final ---
            aviso(Progreso(N_("Guardando el resultado"), 97, tramo=len(tramos), tramos=len(tramos),
                           paginas_hechas=sorted(traducidas), paginas_total=len(paginas), modelo=estado["modelo"]))
            destino_mono.parent.mkdir(parents=True, exist_ok=True)
            if quiere_mono:
                shutil.copyfile(parcial, destino_mono)
                resultado.mono = destino_mono
            if quiere_dual:
                layout.componer_bilingue(pdf, parcial, sorted(traducidas), destino_dual,
                                         alterno=opciones.bilingue_alterno, traduccion_primero=opciones.traduccion_primero)
                resultado.bilingue = destino_dual
            emitir(Progreso(N_("Traduciendo el índice del PDF"), 98, espera="", paginas_hechas=sorted(traducidas),
                            paginas_total=len(paginas), modelo=estado["modelo"]))
            self._traducir_marcadores(pdf, cw, traductor, opciones, resultado.mono, resultado.bilingue, sorted(traducidas))

            aviso(Progreso(N_("Verificando"), 99, paginas_hechas=sorted(traducidas), paginas_total=len(paginas)))
            resultado.verificacion = pdftools.verificar(pdf, resultado.mono or parcial, paginas, lang_in, opciones.lang_out,
                                                        escaneadas_sin_traducir(escaneadas, cw))
            resultado.segundos = time.monotonic() - t0
            resultado.metricas = traductor.metricas_completas() | {
                "segundos_motor": round(resultado.segundos, 1),
                "aciertos_cache": traductor.translate_cache_call_count,
                "peticiones_totales": traductor.translate_call_count,
                "tramos": len(tramos),
                "modelo_final": traductor.modelo_actual,
            }
            resultado.cambios_de_modelo = list(traductor.cambios_de_modelo)
            if ajustes.extraer_terminologia:
                conocidos = {e.original.lower() for e in glossary.cargar_glosario(glossary.rutas_glosario_para(pdf, opciones.glosario_personalizado))}
                resultado.terminos = leer_terminos_extraidos(sorted(cw.glob("chunk*-glossary.csv")), conocidos)
            log.info("Terminado «%s» en %.1f s. Métricas: %s", pdf.name, resultado.segundos, resultado.metricas)
            exito = True
            return resultado
        except ErrorProveedor as exc:
            # Lo que PyLore pide aparte (tablas, iconos, capitales, rescate, páginas escaneadas, marcadores)
            # no pasa por la comprobación de cada tramo: sin esto, la saturación o la cuota agotada llegaban
            # a la cola como «error inesperado» en vez de pausar el trabajo.
            raise error_de_trabajo(exc) from exc
        except TraduccionCancelada as exc:  # la espera de un reintento cortada por cancelar o por un error fatal
            if parar.is_set():
                raise Cancelado() from exc
            if traductor is not None and traductor.error_fatal is not None:
                raise error_de_trabajo(traductor.error_fatal) from exc
            raise
        finally:
            if exito or temporal_trabajo:
                shutil.rmtree(cw, ignore_errors=True)

    # ---------------------------------------------------------------------------------
    def _traducir_marcadores(self, pdf: Path, cw: Path, traductor, opciones, mono: Path | None, bilingue: Path | None,
                             paginas: list[int]) -> None:
        """Marcadores del PDF (el índice que muestra el lector) en el idioma de destino: una petición para
        todo el documento, guardada para reanudar. En el traducido apuntan a las mismas páginas que en el
        original; en el bilingüe, a su posición entre las páginas traducidas. Si falla, se quedan como en
        el original."""
        try:
            with pymupdf.open(pdf) as d:
                toc = d.get_toc(simple=True)
            if not toc or not (mono or bilingue):
                return
            ruta = cw / "bookmarks_translated.json"
            titulos = [e[1] for e in toc]
            guardadas = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
            traducidos = {int(k): v for k, v in guardadas.items()}
            if not traducidos:
                for inicio in range(0, len(titulos), 300):  # índices enormes: en trozos
                    parte = titulos[inicio:inicio + 300]
                    respuesta = traductor.traducir_aparte(layout.prompt_marcadores(parte, i18n.destino(opciones.lang_out).nombre_en))
                    traducidos |= {inicio + i: t for i, t in layout.leer_marcadores(respuesta, len(parte)).items()}
                ruta.write_text(json.dumps(traducidos, ensure_ascii=False), encoding="utf-8")
            nuevo = [[e[0], traducidos.get(i, e[1]), e[2]] for i, e in enumerate(toc)]
            if mono:
                layout.poner_marcadores(mono, nuevo)
            if bilingue:
                layout.poner_marcadores(bilingue, nuevo, paginas)
            log.info("Marcadores traducidos: %d de %d.", len(traducidos), len(toc))
        except (Cancelado, TraduccionCancelada, ErrorCuotaAgotada, ErrorCredenciales):
            raise  # cuota agotada o cancelado: el trabajo se reanuda y lo intenta otra vez
        except Exception:  # noqa: BLE001 - sin marcadores traducidos el PDF sigue siendo válido
            log.exception("No se pudieron traducir los marcadores; se quedan como en el original.")

    def _componer_capitales(self, mono_k: Path, tramo: list[int], lista: list, cw: Path, traductor, opciones) -> None:
        """Traduce (una petición) y compone los párrafos con capital de un tramo que aún no lo estén.
        Lo compuesto se anota en `capitales_hechas.json`; si la petición falla, se reintenta al reanudar."""
        hechas_ruta, trad_ruta = cw / "dropcaps_done.json", cw / "dropcaps_translated.json"
        hechas = set(json.loads(hechas_ruta.read_text(encoding="utf-8"))) if hechas_ruta.exists() else set()
        traducciones = json.loads(trad_ruta.read_text(encoding="utf-8")) if trad_ruta.exists() else {}
        pendientes = [c for c in lista if c.pagina in tramo and c.clave not in hechas]
        if not pendientes:
            return
        sin_traducir = [c for c in pendientes if c.clave not in traducciones]
        if sin_traducir:
            respuesta = traductor.traducir_aparte(
                dropcaps.prompt_traduccion(sin_traducir, i18n.destino(opciones.lang_out).nombre_en))
            traducciones |= dropcaps.leer_traducciones(respuesta, sin_traducir)
            trad_ruta.write_text(json.dumps(traducciones, ensure_ascii=False), encoding="utf-8")
        listas = [c for c in pendientes if c.clave in traducciones]
        por_indice: dict[int, list] = {}
        for c in listas:
            por_indice.setdefault(tramo.index(c.pagina), []).append(c)
        dropcaps.restaurar(mono_k, por_indice, traducciones)
        hechas_ruta.write_text(json.dumps(sorted(hechas | {c.clave for c in listas})), encoding="utf-8")

    def _plan_fuentes(self, pdf: Path, paginas: list[int], lang_out: str, elegidas: dict[str, str], cw: Path) -> dict | None:
        """Con qué fuente se escribe cada familia del original ({familia: Familia | None}); se guarda en
        `fonts_plan.json` para que un trabajo reanudado use las mismas. None si no se pudo decidir (se
        elige párrafo a párrafo, como antes)."""
        ruta = cw / "fonts_plan.json"
        try:
            if ruta.exists():
                return fonts.plan_desde_json(json.loads(ruta.read_text(encoding="utf-8")))
            plan = fonts.planificar(pdf, paginas, lang_out, cw / "fonts", elegidas,
                                    carpeta_elegidas=system.carpeta_datos() / "fonts")
            simple = {clave: e.familia for clave, e in plan.items()}
            ruta.write_text(json.dumps(fonts.plan_a_json(simple), ensure_ascii=False), encoding="utf-8")
            return simple
        except Exception:  # noqa: BLE001 - sin plan se elige párrafo a párrafo, como antes
            log.exception("No se pudo decidir las fuentes del documento.")
            return None

    def _componer_tablas(self, mono_k: Path, original: Path, tramo: list[int], lista: list, cw: Path, traductor, opciones,
                         plan_fuentes: dict | None = None) -> None:
        """Traduce (una petición) las celdas de las tablas de un tramo y las escribe en su sitio. Como con
        las capitales, lo compuesto se anota y una petición fallida se reintenta al reanudar; una celda
        que el modelo no devuelva se escribe en el original, para que la tabla nunca quede vacía."""
        hechas_ruta, trad_ruta = cw / "tables_done.json", cw / "tables_translated.json"
        hechas = set(json.loads(hechas_ruta.read_text(encoding="utf-8"))) if hechas_ruta.exists() else set()
        traducciones = json.loads(trad_ruta.read_text(encoding="utf-8")) if trad_ruta.exists() else {}
        pendientes = [t for t in lista if t.pagina in tramo and t.clave not in hechas]
        if not pendientes:
            return
        sin_traducir = [t for t in pendientes if not any(k.startswith(t.clave + "-") for k in traducciones)]
        if sin_traducir:
            respuesta = traductor.traducir_aparte(
                tables.prompt_traduccion(sin_traducir, i18n.destino(opciones.lang_out).nombre_en))
            traducciones |= tables.leer_traducciones(respuesta, sin_traducir)
            trad_ruta.write_text(json.dumps(traducciones, ensure_ascii=False), encoding="utf-8")
        por_indice: dict[int, list] = {}
        for t in pendientes:
            por_indice.setdefault(tramo.index(t.pagina), []).append(t)
        tables.restaurar(mono_k, por_indice, traducciones, original, cw / "fonts", plan_fuentes, carpeta_iconos=cw / "icons")
        hechas_ruta.write_text(json.dumps(sorted(hechas | {t.clave for t in pendientes})), encoding="utf-8")

    def _componer_iconos(self, mono_k: Path, original: Path, tramo: list[int], lista: list, cw: Path, traductor, opciones,
                         plan_fuentes: dict | None = None) -> None:
        """Traduce (una petición) los párrafos con iconos de un tramo y los compone con el icono dentro de
        la línea. Como con las tablas, lo compuesto se anota y una petición fallida se reintenta al reanudar."""
        hechas_ruta, trad_ruta = cw / "icons_done.json", cw / "icons_translated.json"
        hechas = set(json.loads(hechas_ruta.read_text(encoding="utf-8"))) if hechas_ruta.exists() else set()
        traducciones = json.loads(trad_ruta.read_text(encoding="utf-8")) if trad_ruta.exists() else {}
        pendientes = [p for p in lista if p.pagina in tramo and p.clave not in hechas]
        if not pendientes:
            return
        sin_traducir = [p for p in pendientes if p.clave not in traducciones]
        if sin_traducir:
            respuesta = traductor.traducir_aparte(iconos.prompt_traduccion(sin_traducir, i18n.destino(opciones.lang_out).nombre_en))
            traducciones |= iconos.leer_traducciones(respuesta, sin_traducir)
            trad_ruta.write_text(json.dumps(traducciones, ensure_ascii=False), encoding="utf-8")
        por_indice: dict[int, list] = {}
        for p in pendientes:
            por_indice.setdefault(tramo.index(p.pagina), []).append(p)
        iconos.restaurar(mono_k, por_indice, traducciones, original, cw / "icons", cw / "fonts", plan_fuentes)
        hechas_ruta.write_text(json.dumps(sorted(hechas | {p.clave for p in pendientes})), encoding="utf-8")

    def _traducir_escaneadas(self, mono_k: Path, original: Path, tramo: list[int], escaneadas: list, cw: Path,
                             traductor, opciones, al_pagina: Callable[[int, int], None] | None = None) -> None:
        """Traduce (una petición por tramo) las páginas escaneadas del tramo y las rehace con su fondo.
        Lo traducido se guarda: al reanudar no se vuelve a pedir."""
        del_tramo = [p for p in escaneadas if p.numero in tramo]
        if not del_tramo:
            return
        ruta = cw / "scanned_translated.json"
        traducciones = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
        for intento in (1, 2):  # lo que la primera respuesta no traiga se vuelve a pedir una vez
            faltan = [p for p in del_tramo if p.faltan(traducciones)]
            if not faltan:
                break
            respuesta = traductor.traducir_aparte(
                scanned.prompt_traduccion(faltan, i18n.destino(opciones.lang_out).nombre_en, traducciones))
            traducciones |= scanned.leer_traducciones(respuesta, faltan)
            ruta.write_text(json.dumps(traducciones, ensure_ascii=False), encoding="utf-8")
            if quedan := sum(p.faltan(traducciones) for p in faltan):
                copia = system.carpeta_datos() / "unreadable-reply.txt"
                copia.write_text(respuesta, encoding="utf-8")
                log.warning("Páginas escaneadas (intento %d/2): %d párrafos sin traducir en la respuesta de la IA "
                            "(%d caracteres), guardada en %s.", intento, quedan, len(respuesta), copia)
        hechas = cw / "scanned_done.json"
        ya = set(json.loads(hechas.read_text(encoding="utf-8"))) if hechas.exists() else set()
        pendientes = [p for p in del_tramo if p.numero not in ya]
        if not pendientes:
            return
        try:
            scanned.sustituir(mono_k, original, {n: i for i, n in enumerate(tramo)}, pendientes, traducciones, al_pagina)
        except Exception:  # noqa: BLE001 - la página se queda como estaba (la imagen original)
            log.exception("No se pudieron rehacer las páginas escaneadas.")
            return
        completas = {p.numero for p in pendientes if not p.faltan(traducciones)}  # las demás se reintentan al reanudar
        hechas.write_text(json.dumps(sorted(ya | completas)), encoding="utf-8")

    def _rescatar(self, mono_k: Path, original: Path, tramo: list[int], traductor, opciones,
                  protegidas: dict[int, list] | None = None) -> None:
        """Traduce aparte (una petición) los párrafos que el motor dejó en el idioma original (salvo el
        texto de mapas y portadas, que se deja como en el original a propósito)."""
        try:
            pendientes = [p for p in rescue.buscar(mono_k, original, tramo)
                          if not figures.dentro(pymupdf.Rect(p.caja), (protegidas or {}).get(tramo[p.indice], []))]
        except Exception:  # noqa: BLE001 - sin este paso queda como antes
            log.exception("No se pudieron buscar los párrafos sin traducir.")
            return
        if not pendientes:
            return
        log.info("Párrafos sin traducir en el tramo (págs. %s): %d; se traducen aparte.", tramo[0], len(pendientes))
        respuesta = traductor.traducir_aparte(rescue.prompt_traduccion(pendientes, i18n.destino(opciones.lang_out).nombre_en))
        try:
            rescue.escribir(mono_k, pendientes, rescue.leer_traducciones(respuesta, pendientes))
        except Exception:  # noqa: BLE001
            log.exception("No se pudieron escribir los párrafos traducidos aparte.")

    def _ejecutar_babeldoc(
        self,
        pdf: Path,
        cw: Path,
        k: int,
        paginas: list[int],
        lang_in: str,
        opciones: OpcionesTraduccion,
        ajustes: config.Ajustes,
        traductor: TraductorRolLLM,
        objeto_glosario,
        aviso_tramo: Callable[[str, float, int, int], None],
        parar: threading.Event,
    ) -> None:
        from babeldoc.format.pdf.translation_config import TranslationConfig, WatermarkOutputMode

        salida = Path(tempfile.mkdtemp(prefix=f"chunk{k}_", dir=cw))
        try:
            cfg = TranslationConfig(
                translator=traductor,
                input_file=str(pdf),
                lang_in=lang_in,
                lang_out=opciones.lang_out,
                doc_layout_model=self._modelo_maquetacion,
                pages=pdftools.compactar_paginas(paginas),
                output_dir=str(salida / "output"),
                working_dir=str(salida / "work"),
                no_mono=False,  # el mono siempre se genera: lo usa la vista previa
                # El bilingüe lo monta PyLore al final con el original y el traducido ya reparado
                # (palabras partidas, capitales, tablas, listas): el de BabelDOC no tendría esos arreglos.
                no_dual=True,
                only_include_translated_page=True,
                # Con el agrupador, BabelDOC necesita más hilos para tener lotes que juntar; las
                # peticiones reales a la API las siguen limitando el agrupador y el límite por minuto.
                qps=max(ajustes.concurrencia * ajustes.lotes_por_peticion, 4),
                pool_max_workers=ajustes.concurrencia * max(1, ajustes.lotes_por_peticion),
                use_rich_pbar=False,
                report_interval=0.5,
                watermark_output_mode=WatermarkOutputMode.NoWatermark,
                min_text_length=2,
                custom_system_prompt=prompt.construir_prompt_sistema(lang_in, opciones.lang_out, fragmento=opciones.fragmento, indicaciones=opciones.indicaciones),
                # Letra parecida a la del original (con o sin remates); las fuentes del PDF no se
                # pueden reutilizar porque suelen venir recortadas, sin ñ ni tildes.
                primary_font_family=pdftools.familia_tipografica(pdf, paginas),
                glossaries=[objeto_glosario] if objeto_glosario else None,
                auto_extract_glossary=ajustes.extraer_terminologia,
                save_auto_extracted_glossary=ajustes.extraer_terminologia,
                term_extraction_translator=traductor,
                # Las páginas escaneadas las traduce PyLore aparte (engine/scanned.py): BabelDOC no debe
                # rendirse ante ellas ni usar su modo OCR (sin negritas y con recuadros blancos).
                ocr_workaround=False,
                skip_scanned_detection=True,
            )

            error_evento: list[str] = []
            finalizado: list[bool] = []

            async def consumir() -> None:
                from babeldoc.format.pdf.high_level import async_translate

                async def vigilar(tarea: asyncio.Task) -> None:
                    while not tarea.done():
                        if parar.is_set() or traductor.error_fatal is not None:
                            tarea.cancel()
                            return
                        await asyncio.sleep(0.3)

                async def recorrer() -> None:
                    async for ev in async_translate(cfg):
                        tipo = ev.get("type")
                        if tipo in ("progress_start", "progress_update", "progress_end"):
                            etapa = ETAPAS.get(ev.get("stage", ""), ev.get("stage", ""))
                            aviso_tramo(etapa, float(ev.get("overall_progress", 0.0) or 0.0),
                                        int(ev.get("stage_current", 0) or 0), int(ev.get("stage_total", 0) or 0))
                        elif tipo == "error":
                            error_evento.append(str(ev.get("error", "")))
                            break
                        elif tipo == "finish":
                            finalizado.append(True)
                            break

                tarea = asyncio.ensure_future(recorrer())
                vigia = asyncio.ensure_future(vigilar(tarea))
                try:
                    await tarea
                except asyncio.CancelledError:
                    pass
                finally:
                    vigia.cancel()

            asyncio.run(consumir())

            fatal = traductor.error_fatal
            if fatal is not None:
                raise error_de_trabajo(fatal)
            if parar.is_set():
                raise Cancelado()
            if error_evento:
                texto = error_evento[0]
                if "contains no paragraphs" in texto:
                    # Tramo sin texto (páginas escaneadas o solo ilustraciones): el «traducido» empieza
                    # siendo una copia de esas páginas; las escaneadas las rehace luego engine/scanned.py.
                    log.info("Tramo %d sin texto para el motor: se copian sus páginas.", k + 1)
                    with pymupdf.open(pdf) as original, pymupdf.open() as copia:
                        for n in paginas:
                            copia.insert_pdf(original, from_page=n - 1, to_page=n - 1)
                        copia.save(cw / f"chunk{k:04d}-mono.pdf", garbage=4, deflate=True)
                    return
                if "Scanned" in texto:
                    raise ErrorTraduccion(N_("El PDF parece escaneado. Activa el modo OCR y vuelve a intentarlo."), texto)
                raise ErrorTraduccion(N_("El motor de traducción ha encontrado un error. Los detalles están en el registro."), texto)
            if not finalizado:
                raise ErrorTraduccion(N_("La traducción se interrumpió sin terminar."))

            mono = next(iter(sorted((salida / "output").glob("*.mono.pdf"))), None)
            dual = next(iter(sorted((salida / "output").glob("*.dual.pdf"))), None)
            if mono is None:
                raise ErrorTraduccion(N_("El motor terminó sin generar los PDF esperados."), f"Salida: {list((salida / 'salida').glob('*'))}")
            # Se mueven al final y por orden: un tramo solo cuenta como hecho si su mono existe.
            if dual is not None:
                shutil.move(str(dual), cw / f"chunk{k:04d}-dual.pdf")
            for csv_terminos in (salida / "output").glob("*.glossary.csv"):
                shutil.move(str(csv_terminos), cw / f"chunk{k:04d}-glossary.csv")
                break
            shutil.move(str(mono), cw / f"chunk{k:04d}-mono.pdf")
        finally:
            shutil.rmtree(salida, ignore_errors=True)


_motor_global: MotorBabelDOC | None = None


def motor() -> MotorBabelDOC:
    """Motor compartido por todo el proceso (cola web y CLI)."""
    global _motor_global
    if _motor_global is None:
        _motor_global = MotorBabelDOC()
    return _motor_global


__all__ = [
    "Cancelado",
    "ErrorCuota",
    "ErrorTraduccion",
    "MotorBabelDOC",
    "OpcionesTraduccion",
    "Progreso",
    "ResultadoTraduccion",
    "TraduccionCancelada",
    "motor",
    "rutas_salida",
]
