"""Agrupa varios lotes de BabelDOC en una sola petición al modelo.

BabelDOC prepara lotes pequeños (a menudo 1-6 párrafos) y cada uno viaja con ~900 tokens de
instrucciones fijas. En el nivel gratuito de las APIs lo que se agota son las **peticiones al
día**, así que se juntan los lotes que llegan a la vez desde los hilos de BabelDOC:

    instrucciones (una vez) + pistas y glosario de todos (sin repetir) + párrafos renumerados

y la respuesta se reparte a cada lote con sus ids originales. Si la respuesta conjunta no se
puede repartir (JSON roto, falta algún id), esos lotes se envían por separado: nunca se pierde
texto. Los errores del proveedor (cuota, clave, cancelación) se propagan a todos los lotes.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger("pylore.motor.agrupador")

MARCA_ENTRADA = "## Here is the input:"
MARCA_PISTAS = "## Contextual Hints for Better Translation"
MARCA_GLOSARIO = "## Glossary Tables"
# Bloque de reglas que BabelDOC añade a las instrucciones solo si el lote trae términos de glosario.
_RE_REGLAS_GLOSARIO = re.compile(r"\n## Glossary\n.*?(?=\n## |\Z)", re.DOTALL)
_RE_NUMERO = re.compile(r"^\d+\.\s+")
_RE_VALLA = re.compile(r"^```(?:json)?\s*|\s*```$")


class RespuestaNoRepartible(ValueError):
    """La respuesta conjunta no trae exactamente los ids pedidos."""


@dataclass
class Lote:
    """Un lote de BabelDOC ya desmontado."""

    original: str  # prompt completo tal como lo preparó BabelDOC (para enviarlo solo si hace falta)
    base: str  # instrucciones fijas (todo lo anterior a las pistas), sin las reglas de glosario
    base_completa: str  # instrucciones tal cual (con las reglas de glosario si las había)
    pistas: list[str]  # pistas numeradas, sin el número
    glosario: dict[str, list[str]]  # «### Glossary: nombre» → filas de la tabla
    entradas: list[dict]  # [{"id": 0, "input": "…", "layout_label": "…"}, …]

    @property
    def caracteres(self) -> int:
        return sum(len(str(e.get("input", ""))) for e in self.entradas)


def desmontar(prompt: str) -> Lote | None:
    """Separa un prompt de lote de BabelDOC en sus partes. None si no tiene el formato esperado."""
    if prompt.count(MARCA_ENTRADA) != 1:
        return None
    cabecera, entrada = prompt.split(MARCA_ENTRADA)
    try:
        entradas = json.loads(entrada)
    except json.JSONDecodeError:
        return None
    if not isinstance(entradas, list) or not entradas or not all(isinstance(e, dict) and "id" in e for e in entradas):
        return None
    base, pistas_txt = (cabecera.split(MARCA_PISTAS, 1) + [""])[:2] if MARCA_PISTAS in cabecera else (cabecera, "")
    pistas_txt, glosario_txt = (pistas_txt.split(MARCA_GLOSARIO, 1) + [""])[:2] if MARCA_GLOSARIO in pistas_txt else (pistas_txt, "")
    pistas = [_RE_NUMERO.sub("", linea.strip()) for linea in pistas_txt.splitlines() if _RE_NUMERO.match(linea.strip())]
    glosario: dict[str, list[str]] = {}
    actual = None
    for linea in glosario_txt.splitlines():
        linea = linea.strip()
        if linea.startswith("### "):
            actual = glosario.setdefault(linea, [])
        elif actual is not None and linea.startswith("|") and not linea.startswith("| Source Term") and not set(linea) <= set("|- "):
            actual.append(linea)
    completa = base.rstrip() + "\n\n"
    comparable = re.sub(r"\n{3,}", "\n\n", _RE_REGLAS_GLOSARIO.sub("", completa))
    return Lote(prompt, comparable, completa, pistas, glosario, entradas)


def montar(lotes: list[Lote]) -> tuple[str, list[list[int]]]:
    """Prompt conjunto y, para cada lote, los ids globales que corresponden a sus párrafos."""
    pistas: list[str] = []
    glosario: dict[str, list[str]] = {}
    for lote in lotes:
        pistas += [p for p in lote.pistas if p not in pistas]
        for tabla, filas in lote.glosario.items():
            destino = glosario.setdefault(tabla, [])
            destino += [f for f in filas if f not in destino]
    entradas: list[dict] = []
    mapas: list[list[int]] = []
    for lote in lotes:
        ids = []
        for e in lote.entradas:
            nueva = dict(e, id=len(entradas))
            ids.append(nueva["id"])
            entradas.append(nueva)
        mapas.append(ids)
    # Si algún lote trae glosario, las instrucciones conjuntas llevan las reglas de glosario.
    partes = [next((lote.base_completa for lote in lotes if lote.glosario), lotes[0].base_completa)]
    if pistas or glosario:
        partes.append(MARCA_PISTAS + "\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(pistas, 1)) + "\n\n")
    if glosario:
        partes.append(MARCA_GLOSARIO + "\n\n")
        for tabla, filas in glosario.items():
            partes.append(f"{tabla}\n\n| Source Term | Target Term |\n|-------------|-------------|\n" + "\n".join(filas) + "\n\n")
    partes.append(f"\n{MARCA_ENTRADA}\n\n" + json.dumps(entradas, ensure_ascii=False, indent=2))
    return "".join(partes), mapas


def repartir(respuesta: str, lotes: list[Lote], mapas: list[list[int]]) -> list[str]:
    """Respuesta conjunta → una respuesta JSON por lote, con los ids originales de cada uno."""
    texto = _RE_VALLA.sub("", respuesta.strip())
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise RespuestaNoRepartible(f"JSON no válido: {exc}") from exc
    if not isinstance(datos, list):
        raise RespuestaNoRepartible("la respuesta no es una lista")
    salidas: dict[int, str] = {}
    for d in datos:
        if isinstance(d, dict) and isinstance(d.get("id"), int) and isinstance(d.get("output"), str):
            salidas[d["id"]] = d["output"]
    resultado = []
    for lote, ids in zip(lotes, mapas, strict=True):
        if any(i not in salidas for i in ids):
            raise RespuestaNoRepartible(f"faltan ids: {[i for i in ids if i not in salidas]}")
        resultado.append(json.dumps(
            [{"id": e["id"], "output": salidas[i]} for e, i in zip(lote.entradas, ids, strict=True)], ensure_ascii=False
        ))
    return resultado


@dataclass
class _Pendiente:
    lote: Lote
    listo: threading.Event = field(default_factory=threading.Event)
    respuesta: str | None = None
    error: BaseException | None = None


@dataclass
class EstadisticasAgrupador:
    peticiones: int = 0  # peticiones conjuntas enviadas
    lotes: int = 0  # lotes de BabelDOC atendidos en ellas
    sueltos: int = 0  # lotes reenviados por separado (respuesta no repartible)


class AgrupadorLotes:
    """Junta los lotes que llegan casi a la vez y los envía en una sola petición.

    El primer hilo que llega a un grupo vacío es su «líder»: espera mientras sigan llegando lotes
    (hasta `ventana` segundos sin novedades y como mucho `ventana_maxima` en total, o hasta que el
    grupo se llene), envía la petición conjunta y reparte el resultado al resto de hilos. BabelDOC
    entrega los lotes de forma escalonada (~0,2 s entre uno y otro), de ahí la espera deslizante.
    """

    def __init__(
        self,
        enviar: Callable[[str], str],
        max_lotes: int = 8,
        max_caracteres: int = 12000,
        ventana: float = 0.8,
        ventana_maxima: float = 4.0,
        parar: threading.Event | None = None,
    ) -> None:
        self.enviar = enviar
        self.max_lotes = max(1, max_lotes)
        self.max_caracteres = max_caracteres
        self.ventana = ventana
        self.ventana_maxima = ventana_maxima
        self.parar = parar or threading.Event()
        self.estadisticas = EstadisticasAgrupador()
        self._cond = threading.Condition()
        self._abierto: list[_Pendiente] | None = None  # grupo que aún admite lotes

    def traducir(self, prompt: str) -> str:
        lote = desmontar(prompt) if self.max_lotes > 1 else None
        if lote is None:
            return self.enviar(prompt)
        pendiente = _Pendiente(lote)
        with self._cond:
            lider = self._abierto is None
            if lider:
                self._abierto = []
            grupo = self._abierto
            grupo.append(pendiente)
            if self._lleno(grupo):
                self._abierto = None  # lleno: el siguiente lote abre otro grupo
            self._cond.notify_all()  # despierta al líder: llegó otro lote (o el grupo se llenó)
            if lider:
                inicio = time.monotonic()
                vistos, ultima = 0, inicio
                while self._abierto is grupo and not self.parar.is_set():
                    ahora = time.monotonic()
                    if len(grupo) != vistos:
                        vistos, ultima = len(grupo), ahora
                    resto = min(ultima + self.ventana, inicio + self.ventana_maxima) - ahora
                    if resto <= 0:
                        break
                    self._cond.wait(resto)
                if self._abierto is grupo:
                    self._abierto = None
        if lider:
            self._atender(grupo)
        while not pendiente.listo.wait(0.25):
            if self.parar.is_set():
                from .traductor_llm import TraduccionCancelada

                raise TraduccionCancelada("Cancelado mientras se esperaba la petición conjunta")
        if pendiente.error is not None:
            raise pendiente.error
        assert pendiente.respuesta is not None
        return pendiente.respuesta

    @staticmethod
    def es_definitivo(exc: BaseException) -> bool:
        """Errores que no se arreglan reenviando por separado: cancelación, cuota agotada o clave
        no válida en todos los modelos de la cadena (el traductor ya probó los de respaldo)."""
        from .traductor_llm import TraduccionCancelada

        return isinstance(exc, TraduccionCancelada) or bool(getattr(exc, "cambiar_de_modelo", False))

    def _enviar_por_separado(self, grupo: list[_Pendiente]) -> None:
        for p in grupo:
            self.estadisticas.sueltos += 1
            try:
                p.respuesta = self.enviar(p.lote.original)
            except BaseException as exc_lote:  # noqa: BLE001 - se entrega a su hilo
                p.error = exc_lote
                if self.es_definitivo(exc_lote):  # cuota agotada o cancelado: no seguir gastando
                    for resto in grupo:
                        if resto.respuesta is None and resto.error is None:
                            resto.error = exc_lote
                    return

    def _lleno(self, grupo: list[_Pendiente]) -> bool:
        return len(grupo) >= self.max_lotes or sum(p.lote.caracteres for p in grupo) >= self.max_caracteres

    def _atender(self, grupo: list[_Pendiente]) -> None:
        try:
            if len(grupo) == 1:
                grupo[0].respuesta = self.enviar(grupo[0].lote.original)
                return
            lotes = [p.lote for p in grupo]
            if len({lote.base for lote in lotes}) > 1:  # instrucciones distintas: no se pueden juntar
                for p in grupo:
                    p.respuesta = self.enviar(p.lote.original)
                return
            prompt, mapas = montar(lotes)
            self.estadisticas.peticiones += 1
            self.estadisticas.lotes += len(grupo)
            log.info("Petición conjunta: %d lotes, %d párrafos.", len(grupo), sum(len(m) for m in mapas))
            try:
                respuesta = self.enviar(prompt)
                for p, r in zip(grupo, repartir(respuesta, lotes, mapas), strict=True):
                    p.respuesta = r
            except Exception as exc:  # noqa: BLE001 - se decide abajo si se reparte o se propaga
                if self.es_definitivo(exc):
                    raise
                # Error pasajero de la petición conjunta (servicio saturado, respuesta cortada o mal
                # formada, un fragmento bloqueado): se reenvía cada lote por separado. Si se dejara
                # llegar el error a BabelDOC, retraduciría párrafo a párrafo (decenas de peticiones).
                log.warning("La petición conjunta falló (%s); se envían los %d lotes por separado.", type(exc).__name__, len(grupo))
                self._enviar_por_separado(grupo)
        except BaseException as exc:  # noqa: BLE001 - se entrega a todos los hilos del grupo
            for p in grupo:
                if p.respuesta is None and p.error is None:
                    p.error = exc
        finally:
            for p in grupo:
                p.listo.set()
