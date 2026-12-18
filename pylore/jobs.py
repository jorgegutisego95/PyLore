"""Cola de traducciones: un hilo trabajador procesa los PDF de uno en uno.

- El motor (modelo de maquetación) se carga una vez y se reutiliza para toda la cola.
- La cola se guarda en `data/queue.json`: si el programa se cierra a medias, al volver a abrirlo
  los trabajos pendientes se reanudan desde el último tramo terminado.
- Si se agota la cuota de todos los modelos, el trabajo pasa a «esperando cuota» y se reanuda
  solo cuando se renueva (o cuando el usuario pulsa «Reanudar ahora»).
- Los trabajos terminados pasan a `data/history.json`.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path

from . import config, i18n, pdftools, system, usage
from .engine.pipeline import (
    Cancelado,
    ErrorCuota,
    ErrorTraduccion,
    OpcionesTraduccion,
    Progreso,
    motor,
    salidas_existentes,
    ya_traducido,
)
from .i18n import N_, tr

log = logging.getLogger(__name__)

MAX_HISTORIAL = 300
ESPERA_CUOTA_POR_DEFECTO = 3600.0


class Estado(str, Enum):  # noqa: UP042 - StrEnum cambiaría str(Estado.X) en registros y JSON
    PREPARADO = "preparado"  # añadido, esperando a que el usuario confirme la traducción
    EN_COLA = "en_cola"
    TRADUCIENDO = "traduciendo"
    VERIFICANDO = "verificando"
    ESPERANDO_CUOTA = "esperando_cuota"
    TERMINADO = "terminado"
    ERROR = "error"
    CANCELADO = "cancelado"


ESTADOS_FINALES = {Estado.TERMINADO, Estado.ERROR, Estado.CANCELADO}
ESTADOS_ACTIVOS = {Estado.TRADUCIENDO, Estado.VERIFICANDO}


@dataclass
class Trabajo:
    id: str
    pdf: str
    nombre: str
    opciones: dict
    estado: Estado = Estado.EN_COLA
    creado: float = field(default_factory=time.time)
    inicio: float | None = None
    fin: float | None = None
    porcentaje: float = 0.0
    etapa: str = N_("En cola")
    etapa_actual: int = 0
    etapa_total: int = 0
    segundos_restantes: float | None = None
    paginas: int = 0
    mensaje: str = ""
    mono: str | None = None
    bilingue: str | None = None
    omitido: bool = False
    idioma_origen: str = ""
    ocr_aplicado: bool = False
    metricas: dict = field(default_factory=dict)
    verificacion: dict | None = None
    # Tramos y vista previa
    tramo: int = 0
    tramos: int = 0
    paginas_hechas: list[int] = field(default_factory=list)
    paginas_total: int = 0
    parcial: str | None = None
    modelo: str = ""
    avisos: list[str] = field(default_factory=list)
    # Fuentes del original a las que les faltan letras del idioma de destino ([{clave, nombre}]); None
    # mientras se analizan. Se avisa en la tarjeta para elegir sustituta antes de traducir.
    fuentes_incompletas: list[dict] | None = None
    estimacion: dict = field(default_factory=dict)
    reanudar_en: float | None = None
    # Tiempo traduciendo de verdad (sin contar esperas de cuota ni pausas entre reanudaciones).
    segundos_activos: float = 0.0
    inicio_ejecucion: float | None = None
    auto_reanudar: bool = True  # al renovarse la cuota, seguir solo (casilla «Retomar automáticamente»)
    cuota: dict = field(default_factory=dict)  # detalle del consumo cuando se agotó la cuota (para la interfaz)
    ya_traducido: bool = False  # al añadirlo ya existía su traducción: se pregunta antes de sobrescribirla
    # Retraducción de una sola página de otro trabajo: {"trabajo": id, "pagina": n}. Al terminar,
    # esa página se sustituye en los PDF de aquel trabajo y los archivos de esta se borran.
    sustituye: dict | None = None
    terminos: list[dict] = field(default_factory=list)  # terminología que extrajo BabelDOC (para el glosario)
    # Se quedó a medias al cerrar PyLore: al abrirlo espera a «▶ Seguir» (nada se traduce solo al arrancar).
    interrumpido: bool = False
    # Desde cuándo el modelo no contesta (saturado o con fallos): la interfaz ofrece pasar al modelo de
    # respaldo cuando llevan más de 60 s. None = todo normal (cada ejecución empieza en None).
    espera_desde: float | None = None

    def publico(self) -> dict:
        d = asdict(self)
        d["estado"] = self.estado.value
        return d

    @classmethod
    def desde_dict(cls, d: dict) -> Trabajo:
        d = dict(d)
        d["estado"] = Estado(d.get("estado", "en_cola"))
        nombres = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in d.items() if k in nombres})


def opciones_a_dict(o: OpcionesTraduccion) -> dict:
    d = asdict(o)
    d["glosario_personalizado"] = str(o.glosario_personalizado) if o.glosario_personalizado else None
    return d


def _modelo_valido(modelo: dict) -> dict:
    """{"proveedor", "modelo", "nivel"} comprobado; ValueError si no vale."""
    if not isinstance(modelo, dict):
        raise ValueError(N_("Modelo no válido."))
    proveedor, nombre = str(modelo.get("proveedor", "")), str(modelo.get("modelo", "")).strip()
    nivel = str(modelo.get("nivel") or config.NIVEL_POR_DEFECTO)
    if proveedor not in config.PROVEEDORES_VALIDOS or not nombre or len(nombre) > 120 or any(c.isspace() for c in nombre):
        raise ValueError(N_("Modelo no válido."))
    if nivel not in config.NIVELES_RAZONAMIENTO:
        raise ValueError(N_("Nivel de razonamiento no válido."))
    return {"proveedor": proveedor, "modelo": nombre, "nivel": nivel}


def opciones_desde_dict(d: dict) -> OpcionesTraduccion:
    d = dict(d)
    if d.get("glosario_personalizado"):
        d["glosario_personalizado"] = Path(d["glosario_personalizado"])
    nombres = OpcionesTraduccion.__dataclass_fields__.keys()
    return OpcionesTraduccion(**{k: v for k, v in d.items() if k in nombres})


def sumar_metricas(a: dict, b: dict) -> dict:
    """Suma las métricas numéricas de dos ejecuciones (las de texto, como el modelo final, de la última)."""
    salida = dict(a)
    for k, v in (b or {}).items():
        salida[k] = salida.get(k, 0) + v if isinstance(v, (int, float)) and isinstance(salida.get(k, 0), (int, float)) else v
    return salida


class EstimadorTiempo:
    """Tiempo restante a partir del ritmo de avance (media móvil, ignora el arranque)."""

    def __init__(self) -> None:
        self.muestras: list[tuple[float, float]] = []

    def actualizar(self, porcentaje: float) -> float | None:
        ahora = time.monotonic()
        self.muestras.append((ahora, porcentaje))
        self.muestras = [m for m in self.muestras if ahora - m[0] <= 300]
        t0, p0 = self.muestras[0]
        if porcentaje < 5 or ahora - t0 < 5 or porcentaje <= p0:
            return None
        ritmo = (porcentaje - p0) / (ahora - t0)
        return max(0.0, (100 - porcentaje) / ritmo)


MAX_FRAGMENTO = 1500  # caracteres de texto seleccionado que se mandan al modelo al retraducir
MAX_INDICACIONES = 1000  # caracteres de indicaciones del usuario


class GestorTrabajos:
    def __init__(self, carpeta_datos: Path | None = None) -> None:
        self.carpeta = carpeta_datos or system.carpeta_datos()
        self.carpeta.mkdir(parents=True, exist_ok=True)
        self.ruta_cola = self.carpeta / "queue.json"
        self.ruta_historial = self.carpeta / "history.json"
        self._trabajos: dict[str, Trabajo] = {}
        self._orden: list[str] = []
        self._cancelaciones: dict[str, threading.Event] = {}
        self._cambiadores: dict[str, Callable[[], str]] = {}  # pasar al modelo de respaldo, de lo que está traduciendo
        self._lock = threading.RLock()
        self._hay_trabajo = threading.Condition(self._lock)
        self._version = 0
        self._hilo: threading.Thread | None = None
        self._parar_todo = threading.Event()
        self.pausada = False
        self.al_terminar: list[Callable[[Trabajo], None]] = []
        self._cargar_cola()

    # --- Persistencia --------------------------------------------------------------
    def _cargar_cola(self) -> None:
        if not self.ruta_cola.is_file():
            return
        try:
            datos = json.loads(self.ruta_cola.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("No se pudo leer la cola guardada; se ignora.")
            return
        if isinstance(datos, dict):
            self.pausada = bool(datos.get("pausada", False))
            lista = datos.get("trabajos", [])
        else:  # formato antiguo: lista
            lista = datos
        for d in lista:
            t = Trabajo.desde_dict(d)
            if t.estado in ESTADOS_FINALES:
                continue
            if t.estado == Estado.PREPARADO and not t.interrumpido:
                t.etapa = N_("Pendiente de confirmar")  # sigue esperando a que el usuario lo confirme: no gasta nada
            else:
                # A medias, en cola o esperando cuota: nada se traduce solo al abrir PyLore (ni gasta cuota).
                # Espera a «▶ Seguir», que lo retoma donde se quedó.
                t.estado, t.interrumpido, t.reanudar_en = Estado.PREPARADO, True, None
                t.etapa, t.segundos_restantes = N_("En pausa: pulsa «▶ Seguir» para continuar"), None
            self._trabajos[t.id] = t
            self._orden.append(t.id)
            if not t.interrumpido and t.fuentes_incompletas is None:  # se cerró a mitad del análisis
                threading.Thread(target=self._analizar_fuentes, args=(t,), name="analisis-fuentes", daemon=True).start()
            self._cancelaciones[t.id] = threading.Event()
        if self._orden:
            log.info("%d trabajo(s) pendiente(s) de la sesión anterior: esperan a que se pulse «Seguir».", len(self._orden))

    def _guardar_cola(self) -> None:
        pendientes = [self._trabajos[i].publico() for i in self._orden if self._trabajos[i].estado not in ESTADOS_FINALES]
        self._escribir_json(self.ruta_cola, {"pausada": self.pausada, "trabajos": pendientes})

    def _escribir_json(self, ruta: Path, datos) -> None:
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        tmp.replace(ruta)

    def historial(self) -> list[dict]:
        if not self.ruta_historial.is_file():
            return []
        try:
            return json.loads(self.ruta_historial.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _al_historial(self, t: Trabajo) -> None:
        h = [x for x in self.historial() if x.get("id") != t.id]
        h.insert(0, t.publico())
        self._escribir_json(self.ruta_historial, h[:MAX_HISTORIAL])

    def borrar_historial(self) -> None:
        with self._lock:
            visibles = set(self._orden)
            for x in self.historial():
                if x.get("id") not in visibles:
                    self._borrar_carpeta_trabajo(x.get("id", ""))
            self._escribir_json(self.ruta_historial, [])
            self._tocar()

    def _borrar_carpeta_trabajo(self, id_trabajo: str) -> None:
        if id_trabajo and id_trabajo.isalnum():
            shutil.rmtree(self.carpeta / "jobs" / id_trabajo, ignore_errors=True)

    def _carpeta_trabajo(self, id_trabajo: str) -> Path:
        ruta = self.carpeta / "jobs" / id_trabajo
        ruta.mkdir(parents=True, exist_ok=True)
        return ruta

    # --- API pública ---------------------------------------------------------------
    @property
    def detenido(self) -> bool:
        return self._parar_todo.is_set()

    @property
    def version(self) -> int:
        return self._version

    def _tocar(self) -> None:
        self._version += 1

    def anadir(self, pdf: Path, opciones: OpcionesTraduccion, confirmar: bool = False) -> Trabajo:
        """Añade un PDF. Con `confirmar=True` queda «pendiente de confirmar» (no gasta nada hasta que
        el usuario pulsa Traducir); si no, entra directamente en la cola."""
        pdf = pdf.resolve()
        with self._lock:
            for i in self._orden:
                t = self._trabajos[i]
                if (t.estado not in ESTADOS_FINALES and Path(t.pdf) == pdf and t.opciones.get("paginas") == opciones.paginas
                        and not (opciones.fragmento or opciones.indicaciones)):  # una revisión pedida nunca se descarta
                    return t  # ya está en la cola
        estimacion: dict = {}
        try:
            paginas = pdftools.analizar_paginas(opciones.paginas, pdftools.numero_paginas(pdf))
            ajustes = config.cargar_ajustes()
            estimacion = pdftools.estimar_peticiones(pdf, paginas, ajustes.lotes_por_peticion)
            estimacion["prevision"] = usage.prevision(ajustes.proveedor, ajustes.modelo, estimacion["peticiones"])
        except Exception:  # noqa: BLE001 - la estimación es orientativa
            pass
        with self._lock:
            t = Trabajo(id=uuid.uuid4().hex[:12], pdf=str(pdf), nombre=pdf.name, opciones=opciones_a_dict(opciones),
                        estimacion=estimacion, paginas_total=estimacion.get("paginas", 0))
            if confirmar:
                t.estado, t.etapa = Estado.PREPARADO, N_("Pendiente de confirmar")
                try:
                    t.ya_traducido = ya_traducido(pdf, opciones)
                except Exception:  # noqa: BLE001 - sin poder comprobarlo, se trata como nuevo
                    t.ya_traducido = False
            self._trabajos[t.id] = t
            self._orden.append(t.id)
            self._cancelaciones[t.id] = threading.Event()
            self._guardar_cola()
            self._tocar()
            self._hay_trabajo.notify_all()
            log.info("Añadido a la cola: %s", pdf)
        if confirmar:
            threading.Thread(target=self._analizar_fuentes, args=(t,), name="analisis-fuentes", daemon=True).start()
        return t

    def _analizar_fuentes(self, t: Trabajo) -> None:
        """Busca, sin gastar cuota, las fuentes del original que no sirven tal cual para el idioma de destino."""
        from .engine import fonts

        try:
            pdf = Path(t.pdf)
            paginas = pdftools.analizar_paginas(t.opciones.get("paginas"), pdftools.numero_paginas(pdf))
            analisis = fonts.analizar(pdf, paginas, t.opciones.get("lang_out") or i18n.DESTINO_POR_DEFECTO)
            incompletas = [{"clave": e.clave, "nombre": fonts.nombre_familia(e.nombre)} for e in analisis if not e.completa]
        except Exception:  # noqa: BLE001 - sin análisis se traduce igual (con la más parecida)
            log.exception("No se pudieron analizar las fuentes de %s.", t.pdf)
            incompletas = []
        with self._lock:
            t.fuentes_incompletas = incompletas
            self._tocar()

    def confirmar(self, ids: list[str] | None = None, sobrescribir: bool = False) -> int:
        """Pasa a la cola los trabajos pendientes de confirmar (todos si `ids` es None). Con
        `sobrescribir`, a los que ya estaban traducidos se les borra la traducción anterior (y lo que
        quedara a medias) y se traducen de nuevo sin usar la caché; sin él, se reutiliza la anterior."""
        with self._lock:
            n = 0
            for i in self._orden:
                t = self._trabajos[i]
                if t.estado == Estado.PREPARADO and (ids is None or i in ids):
                    if t.ya_traducido and sobrescribir:
                        opciones = opciones_desde_dict(t.opciones)
                        for ruta in salidas_existentes(Path(t.pdf), opciones):
                            ruta.unlink(missing_ok=True)
                            log.info("Se borra la traducción anterior para rehacerla: %s", ruta)
                        self._borrar_carpeta_trabajo(t.id)
                        t.opciones = {**t.opciones, "forzar": True, "ignorar_cache": True}
                        t.ya_traducido = False
                    t.estado, t.etapa, t.interrumpido = Estado.EN_COLA, N_("En cola"), False
                    n += 1
            if n:
                self._guardar_cola()
                self._tocar()
                self._hay_trabajo.notify_all()
            return n

    def cancelar(self, id_trabajo: str) -> bool:
        with self._lock:
            t = self._trabajos.get(id_trabajo)
            if t is None or t.estado in ESTADOS_FINALES:
                return False
            self._cancelaciones[id_trabajo].set()
            if t.estado in (Estado.PREPARADO, Estado.EN_COLA, Estado.ESPERANDO_CUOTA):
                self._finalizar(t, Estado.CANCELADO, N_("Cancelado. Lo ya traducido se conserva si lo reintentas."))
            else:
                t.etapa = N_("Cancelando…")
                self._tocar()
            return True

    def cambiar_modelo(self, id_trabajo: str) -> str:
        """Pasa ya al modelo de respaldo de Ajustes. ValueError (texto marcado para el catálogo) si no se puede."""
        with self._lock:
            t = self._trabajos.get(id_trabajo)
            cambiar = self._cambiadores.get(id_trabajo)
            if t is None or t.estado not in (Estado.TRADUCIENDO, Estado.VERIFICANDO) or cambiar is None:
                raise ValueError(N_("Ese trabajo no está traduciendo ahora."))
        return cambiar()  # fuera del cerrojo: avisa al progreso, que lo toma

    def retraducir_pagina(self, id_trabajo: str, pagina: int, modelo: dict | None = None,
                          fragmento: str | None = None, indicaciones: str | None = None) -> Trabajo:
        """Encola la retraducción de UNA página de un trabajo terminado (sin caché, con las mismas
        opciones). Al terminar, la página nueva sustituye a la vieja en sus PDF. `modelo`
        ({"proveedor", "modelo", "nivel"}) permite usar otro modelo, por ejemplo uno más potente.
        `fragmento` (lo que el usuario seleccionó de la traducción) e `indicaciones` (lo que pide) se
        añaden a las instrucciones del modelo."""
        # Sin los puntos guía de un índice («Introducción ........ 4»): solo hacen ruido.
        fragmento = re.sub(r"([.·_…-])\1{3,}", " … ", str(fragmento or ""))
        fragmento = " ".join(fragmento.split())[:MAX_FRAGMENTO] or None
        indicaciones = str(indicaciones or "").strip()[:MAX_INDICACIONES] or None
        if modelo is not None:
            modelo = _modelo_valido(modelo)
        original = self.buscar_en_historial(id_trabajo)
        if not original or not original.get("mono") or not Path(original["mono"]).is_file():
            raise ValueError(N_("Ese trabajo no tiene una traducción terminada."))
        opciones = dict(original.get("opciones") or {})
        total = pdftools.numero_paginas(Path(original["pdf"]))
        if pagina not in pdftools.analizar_paginas(opciones.get("paginas"), total):
            raise ValueError(N_("Esa página no forma parte de la traducción."))
        opciones.update(paginas=str(pagina), forzar=True, ignorar_cache=True, modelo_preferido=modelo,
                        fragmento=fragmento, indicaciones=indicaciones)
        t = self.anadir(Path(original["pdf"]), opciones_desde_dict(opciones))
        with self._lock:
            t.sustituye = {"trabajo": id_trabajo, "pagina": pagina}
            t.nombre = tr("{nombre} · página {n}", nombre=original.get("nombre") or Path(original["pdf"]).name, n=pagina)
            self._guardar_cola()
            self._tocar()
        return t

    def _sustituir_pagina(self, t: Trabajo) -> str | None:
        """Pone la página retraducida en los PDF del trabajo original. Devuelve el mensaje final.

        El PDF traducido tiene el documento entero con la numeración original (la página n es la n); el
        bilingüe, solo las páginas traducidas (la n va en su posición dentro de esa lista). La retraducción
        también trae el documento entero en su PDF traducido, o solo esa página (según de dónde venga)."""
        import pymupdf

        datos = self.buscar_en_historial(t.sustituye["trabajo"]) if t.sustituye else None
        pagina = (t.sustituye or {}).get("pagina")
        if not datos or not pagina:
            return None
        total = pdftools.numero_paginas(Path(datos["pdf"]))
        hechas = pdftools.analizar_paginas((datos.get("opciones") or {}).get("paginas"), total)
        hechos = []
        for tipo, nuevo in (("mono", t.mono), ("bilingue", t.bilingue)):
            destino = Path(datos.get(tipo) or "")
            if not nuevo or not destino.is_file() or not Path(nuevo).is_file() or Path(nuevo) == destino:
                continue
            try:
                with pymupdf.open(destino) as doc, pymupdf.open(nuevo) as pieza:
                    cuantas = 1
                    if doc.page_count == total:
                        indice = pagina - 1
                    elif doc.page_count == len(hechas):
                        indice = hechas.index(pagina)
                    elif tipo == "bilingue" and doc.page_count == 2 * len(hechas) and pieza.page_count == 2:
                        indice, cuantas = 2 * hechas.index(pagina), 2  # bilingüe en páginas alternas
                    else:
                        log.warning("No se sustituye la página %d en %s (%d páginas; se esperaban %d o %d).",
                                    pagina, destino.name, doc.page_count, total, len(hechas))
                        continue
                    origen = pagina - 1 if pieza.page_count == total and total > 1 else 0
                    toc = doc.get_toc(simple=True)  # al borrar la página se perdería su marcador
                    doc.delete_pages(from_page=indice, to_page=indice + cuantas - 1)
                    doc.insert_pdf(pieza, from_page=origen, to_page=origen + cuantas - 1, start_at=indice)
                    if toc:
                        doc.set_toc(toc)
                    temporal = destino.with_suffix(".tmp.pdf")
                    doc.save(temporal, garbage=4, deflate=True)
                system.reemplazar(temporal, destino)
                Path(nuevo).unlink(missing_ok=True)
                hechos.append(destino)
                setattr(t, tipo, str(destino))  # los botones del trabajo abren el documento completo
            except Exception:  # noqa: BLE001 - si falla, se queda la página nueva aparte
                log.exception("No se pudo sustituir la página %d en %s", pagina, destino)
        if not hechos:
            return tr("Página {n} retraducida, pero no se pudo sustituir en el PDF: está aparte en la carpeta de traducciones.", n=pagina)
        log.info("Página %d sustituida en %s.", pagina, ", ".join(p.name for p in hechos))
        return tr("Página {n} retraducida y sustituida en «{archivo}».", n=pagina, archivo=hechos[0].name)

    def reintentar(self, id_trabajo: str) -> Trabajo | None:
        """Vuelve a poner en cola un trabajo con error o cancelado; continúa desde sus tramos guardados."""
        with self._lock:
            t = self._trabajos.get(id_trabajo)
            if t is None:
                datos = next((x for x in self.historial() if x.get("id") == id_trabajo), None)
                if datos is None:
                    return None
                t = Trabajo.desde_dict(datos)
                self._trabajos[t.id] = t
                self._orden.append(t.id)
            if t.estado not in ESTADOS_FINALES and t.estado != Estado.ESPERANDO_CUOTA:
                return t
            t.estado, t.etapa, t.mensaje, t.fin, t.reanudar_en = Estado.EN_COLA, N_("En cola"), "", None, None
            t.porcentaje, t.segundos_restantes = 0.0, None
            self._cancelaciones[t.id] = threading.Event()
            self._guardar_cola()
            self._tocar()
            self._hay_trabajo.notify_all()
            return t

    def fijar_auto_reanudar(self, id_trabajo: str, activo: bool) -> bool:
        with self._lock:
            t = self._trabajos.get(id_trabajo)
            if t is None:
                return False
            t.auto_reanudar = bool(activo)
            self._guardar_cola()
            self._tocar()
            self._hay_trabajo.notify_all()
            return True

    def reanudar_ahora(self, id_trabajo: str) -> bool:
        with self._lock:
            t = self._trabajos.get(id_trabajo)
            if t is None or t.estado != Estado.ESPERANDO_CUOTA:
                return False
            t.reanudar_en = time.time()
            t.auto_reanudar = True  # «Reanudar ahora» es una orden explícita
            self._guardar_cola()
            self._tocar()
            self._hay_trabajo.notify_all()
            return True

    def mover(self, id_trabajo: str, delta: int) -> bool:
        with self._lock:
            if id_trabajo not in self._orden:
                return False
            i = self._orden.index(id_trabajo)
            j = max(0, min(len(self._orden) - 1, i + delta))
            self._orden.insert(j, self._orden.pop(i))
            self._guardar_cola()
            self._tocar()
            return True

    def pausar(self, pausada: bool) -> None:
        with self._lock:
            self.pausada = pausada
            self._guardar_cola()
            self._tocar()
            self._hay_trabajo.notify_all()

    def quitar(self, id_trabajo: str) -> bool:
        """Quita de la lista visible un trabajo terminado (sigue en el historial) o uno pendiente de
        confirmar (no llegó a empezar: no deja rastro)."""
        with self._lock:
            t = self._trabajos.get(id_trabajo)
            if t is None or (t.estado not in ESTADOS_FINALES and t.estado != Estado.PREPARADO):
                return False
            self._orden.remove(id_trabajo)
            del self._trabajos[id_trabajo]
            if t.estado == Estado.TERMINADO:
                self._borrar_carpeta_trabajo(id_trabajo)
            self._tocar()
            return True

    def obtener(self, id_trabajo: str) -> Trabajo | None:
        with self._lock:
            return self._trabajos.get(id_trabajo)

    def buscar_en_historial(self, id_trabajo: str) -> dict | None:
        t = self.obtener(id_trabajo)
        if t:
            return t.publico()
        return next((x for x in self.historial() if x.get("id") == id_trabajo), None)

    def instantanea(self) -> dict:
        with self._lock:
            return {
                "version": self._version,
                "pausada": self.pausada,
                "trabajos": [self._trabajos[i].publico() for i in self._orden],
            }

    def esperar_cambio(self, version: int, timeout: float) -> int:
        """Bloquea hasta que cambie el estado (o venza el plazo). Devuelve la versión actual."""
        fin = time.monotonic() + timeout
        while self._version == version and time.monotonic() < fin and not self._parar_todo.is_set():
            time.sleep(0.2)
        return self._version

    def iniciar(self) -> None:
        if self._hilo and self._hilo.is_alive():
            return
        self._hilo = threading.Thread(target=self._bucle, name="trabajador-traduccion", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._parar_todo.set()
        with self._lock:
            for ev in self._cancelaciones.values():
                ev.set()
            self._hay_trabajo.notify_all()

    def ocupado(self) -> bool:
        with self._lock:
            return any(self._trabajos[i].estado in ESTADOS_ACTIVOS | {Estado.EN_COLA} for i in self._orden)

    def cambiar_datos(self, cambiar: Callable[[], object]) -> object:
        """Ejecuta `cambiar`, que reescribe la carpeta de datos, sin que nadie añada ni traduzca mientras,
        y vuelve a leer la cola. RuntimeError (sin cambiar nada) si hay algo traduciéndose o en cola."""
        with self._lock:
            if self.ocupado():
                raise RuntimeError("hay trabajos en marcha")
            self._guardar_cola()
            try:
                return cambiar()
            finally:
                self._trabajos.clear()
                self._orden.clear()
                self._cancelaciones.clear()
                self._cargar_cola()
                self._tocar()

    def esperar_vacia(self) -> None:
        while self.ocupado() and not self._parar_todo.is_set():
            time.sleep(0.5)

    # --- Trabajador ------------------------------------------------------------------
    def _siguiente(self) -> Trabajo | None:
        with self._lock:
            while not self._parar_todo.is_set():
                if not self.pausada:
                    ahora = time.time()
                    for i in self._orden:
                        t = self._trabajos[i]
                        if t.estado == Estado.EN_COLA:
                            return t
                        if t.estado == Estado.ESPERANDO_CUOTA and t.auto_reanudar and (t.reanudar_en or 0) <= ahora:
                            return t
                self._hay_trabajo.wait(timeout=1.0)
        return None

    @staticmethod
    def _acumular_tiempo(t: Trabajo) -> None:
        if t.inicio_ejecucion:
            t.segundos_activos += time.time() - t.inicio_ejecucion
            t.inicio_ejecucion = None

    def _finalizar(self, t: Trabajo, estado: Estado, mensaje: str) -> None:
        self._acumular_tiempo(t)
        t.estado, t.mensaje, t.fin = estado, mensaje, time.time()
        t.segundos_restantes, t.espera_desde = None, None
        self._cambiadores.pop(t.id, None)
        if estado == Estado.TERMINADO:
            t.porcentaje, t.etapa = 100.0, "Terminado"
        else:
            t.etapa = {Estado.ERROR: "Error", Estado.CANCELADO: "Cancelado"}[estado]
        self._guardar_cola()
        self._al_historial(t)
        self._tocar()
        for funcion in self.al_terminar:
            try:
                funcion(t)
            except Exception:  # noqa: BLE001
                log.exception("Error en el aviso de fin de trabajo")

    def _bucle(self) -> None:
        while not self._parar_todo.is_set():
            t = self._siguiente()
            if t is None:
                return
            self._procesar(t)

    def _procesar(self, t: Trabajo) -> None:
        parar = self._cancelaciones[t.id]
        estimador = EstimadorTiempo()
        previas = dict(t.metricas or {})  # de ejecuciones anteriores (reanudaciones): se suman
        with self._lock:
            t.estado, t.inicio, t.etapa, t.mensaje, t.reanudar_en = Estado.TRADUCIENDO, t.inicio or time.time(), N_("Empezando"), "", None
            t.inicio_ejecucion, t.espera_desde = time.time(), None
            self._cambiadores.pop(t.id, None)
            self._guardar_cola()
            self._tocar()

        def al_progresar(p: Progreso) -> None:
            with self._lock:
                if parar.is_set():
                    return
                t.porcentaje = round(max(t.porcentaje, p.porcentaje), 1)
                if p.mensaje:
                    t.mensaje = p.mensaje
                elif p.etapa != t.etapa:
                    t.mensaje = ""  # el aviso de una etapa («descarga ~300 MB…») no sigue en la siguiente
                t.etapa, t.etapa_actual, t.etapa_total = p.etapa, p.etapa_actual, p.etapa_total
                if p.cambiar_modelo is not None:
                    self._cambiadores[t.id] = p.cambiar_modelo
                if p.espera is not None:
                    t.mensaje = p.espera
                    t.espera_desde = (t.espera_desde or time.time()) if p.espera else None
                if p.cambio_modelo:
                    t.espera_desde = None
                if p.tramos:
                    t.tramo, t.tramos = p.tramo, p.tramos
                if p.paginas_hechas is not None:
                    t.paginas_hechas = p.paginas_hechas
                if p.paginas_total:
                    t.paginas_total = p.paginas_total
                if p.modelo:
                    t.modelo = p.modelo
                if p.parcial:
                    t.parcial = p.parcial
                if p.cambio_modelo and p.cambio_modelo not in t.avisos:
                    t.avisos.append(p.cambio_modelo)
                if p.metricas is not None:
                    t.metricas = sumar_metricas(previas, p.metricas)
                if p.etapa == N_("Verificando"):
                    t.estado = Estado.VERIFICANDO
                t.segundos_restantes = estimador.actualizar(t.porcentaje)
                self._tocar()

        ajustes = config.cargar_ajustes()
        try:
            res = motor().traducir(
                Path(t.pdf), opciones_desde_dict(t.opciones), ajustes, al_progresar, parar, self._carpeta_trabajo(t.id)
            )
        except Cancelado:
            with self._lock:
                if self._parar_todo.is_set():
                    # Se cierra PyLore (o se actualiza): no es una cancelación. El trabajo sigue en la lista
                    # con lo ya traducido y, al volver a abrir, espera a «▶ Seguir».
                    self._acumular_tiempo(t)
                    t.estado, t.interrumpido, t.segundos_restantes = Estado.PREPARADO, True, None
                    t.etapa = N_("En pausa: pulsa «▶ Seguir» para continuar")
                    self._guardar_cola()
                    return
                self._finalizar(t, Estado.CANCELADO, N_("Traducción cancelada. Lo ya traducido se conserva si lo reintentas."))
            return
        except ErrorCuota as exc:
            with self._lock:
                if getattr(exc, "saturado", False):
                    # Saturación del servicio (no es la cuota): siempre se espera y se sigue solo.
                    self._acumular_tiempo(t)
                    t.estado, t.reanudar_en = Estado.ESPERANDO_CUOTA, time.time() + (exc.espera or 900)
                    t.etapa = N_("Esperando a que el servicio se descongestione")
                    t.mensaje = exc.mensaje_usuario
                    t.segundos_restantes = None
                    t.cuota = {"modelos": usage.de_hoy(), "agotada_en": time.time(), "saturado": True}
                    log.warning("Trabajo %s en pausa por saturación del servicio.", t.id)
                    self._guardar_cola()
                    self._tocar()
                elif ajustes.al_agotar_cuota == "esperar" and not exc.permanente:
                    espera = (exc.espera or ESPERA_CUOTA_POR_DEFECTO) + 60
                    self._acumular_tiempo(t)
                    t.estado, t.reanudar_en = Estado.ESPERANDO_CUOTA, time.time() + espera
                    t.etapa = N_("Esperando a que se renueve la cuota")
                    t.mensaje = (
                        N_("Se ha agotado la cuota de todos los modelos configurados. Lo traducido está guardado y "
                        "la traducción seguirá sola cuando se renueve (deja el programa abierto) o al pulsar «Reanudar ahora».")
                    )
                    t.segundos_restantes = None
                    t.cuota = {"modelos": usage.de_hoy(), "agotada_en": time.time()}
                    log.warning("Trabajo %s en espera de cuota durante %.0f s.", t.id, espera)
                    self._guardar_cola()
                    self._tocar()
                else:
                    self._finalizar(t, Estado.ERROR, exc.mensaje_usuario)
            return
        except ErrorTraduccion as exc:
            log.error("Error traduciendo %s: %s", t.pdf, exc)
            with self._lock:
                self._finalizar(t, Estado.ERROR, exc.mensaje_usuario)
            return
        except Exception:  # noqa: BLE001 - el usuario ve un mensaje amable; el detalle va al .log
            log.exception("Error inesperado traduciendo %s", t.pdf)
            with self._lock:
                self._finalizar(t, Estado.ERROR, N_("Ha ocurrido un error inesperado. Los detalles están en el registro técnico."))
            return

        with self._lock:
            t.mono = str(res.mono) if res.mono else None
            t.bilingue = str(res.bilingue) if res.bilingue else None
            t.parcial = None
            t.omitido, t.idioma_origen, t.ocr_aplicado = res.omitido, res.idioma_origen, res.ocr_aplicado
            t.paginas, t.metricas = res.paginas_traducidas, sumar_metricas(previas, res.metricas)
            t.verificacion = res.verificacion.como_dict() if res.verificacion else None
            t.terminos = list(getattr(res, "terminos", []) or [])
            for aviso in res.cambios_de_modelo:
                if aviso not in t.avisos:
                    t.avisos.append(aviso)
            if res.omitido:
                mensaje = N_("Ya estaba traducido: se reutiliza el resultado anterior.")
            elif res.verificacion and res.verificacion.estado != "ok":
                n = len(res.verificacion.sospechosas)
                mensaje = tr("Traducido. Revisa {n} página(s) marcadas en la verificación.", n=n) if n else tr("Traducido con avisos.")
            else:
                mensaje = N_("Traducción completa y verificada.")
            if t.terminos and not t.sustituye:
                mensaje = tr("{m} El motor ha encontrado {n} término(s): pulsa «Autocompletar glosario» para revisarlos y añadirlos.",
                             m=tr(mensaje), n=len(t.terminos))
            if t.sustituye:
                mensaje = self._sustituir_pagina(t) or mensaje
            self._finalizar(t, Estado.TERMINADO, mensaje)
