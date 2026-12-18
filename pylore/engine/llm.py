"""Agrupa varios lotes de BabelDOC en una sola petición al modelo.

BabelDOC prepara lotes pequeños (a menudo 1-6 párrafos) y cada uno viaja con ~900 tokens de
instrucciones fijas. En el nivel gratuito de las APIs lo que se agota son las **peticiones al
día**, así que se juntan los lotes que llegan a la vez desde los hilos de BabelDOC:

    instrucciones (una vez) + pistas y glosario de todos (sin repetir) + párrafos renumerados

y la respuesta se reparte a cada lote con sus ids originales. Si la respuesta conjunta no se
puede repartir (JSON roto, falta algún id), esos lotes se envían por separado: nunca se pierde
texto. Los errores del proveedor (cuota, clave, cancelación) se propagan a todos los lotes.

Traductor para BabelDOC que usa la capa de proveedores (hoy: Gemini con google-genai).

- Limita peticiones por minuto (las cuotas del plan gratuito son por minuto y por día).
- Errores pasajeros (servicio saturado 503, 429 por minuto, red): un FRENO común para todos los
  hilos. Al primer fallo todos esperan juntos (5 s, 10 s, 20 s… hasta 2 min) y, mientras dura la
  racha, solo sale una petición de prueba a la vez. Así un pico de demanda de Google no se convierte
  en cientos de reintentos (cada uno cuenta como petición) ni en la retraducción párrafo a párrafo
  de BabelDOC. Si la racha llega a `INTENTOS_SATURACION` fallos seguidos, se pasa al siguiente modelo o
  el trabajo se pausa y sigue solo más tarde (`ErrorSaturacion`).
- Ante errores fatales (cuota diaria agotada, clave no válida, modelo inexistente) pasa al
  siguiente modelo de la cadena de respaldo; si no quedan, se detiene a la primera sin gastar
  más peticiones y avisa al motor.
- Si el servicio responde «demasiadas peticiones», reduce solo el ritmo (peticiones/minuto).
- Cuenta llamadas reales, reintentos, aciertos de caché y tokens (para las métricas).
- Junta en una sola petición los lotes que BabelDOC prepara a la vez (`AgrupadorLotes`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from babeldoc.translator.translator import BaseTranslator
from babeldoc.utils.atomic_integer import AtomicInteger

from .. import usage
from ..i18n import N_, tr
from ..providers import ClienteLLM, ErrorProveedor
from ..providers.base import (
    ErrorContenidoBloqueado,
    ErrorCuotaAgotada,
    ErrorLimiteTemporal,
    ErrorServicio,
    motivo_legible,
    tipo_de_error,
)

# ─── agrupador ─────────────────────────────────────────────────────────────────────────────────

log = logging.getLogger(__name__)

MARCA_ENTRADA = "## Here is the input:"
MARCA_PISTAS = "## Contextual Hints for Better Translation"
MARCA_GLOSARIO = "## Glossary Tables"
# Bloque de reglas que BabelDOC añade a las instrucciones solo si el lote trae términos de glosario.
_RE_REGLAS_GLOSARIO = re.compile(r"\n## Glossary\n.*?(?=\n## |\Z)", re.DOTALL)
_RE_NUMERO = re.compile(r"^\d+\.\s+")
_RE_VALLA = re.compile(r"^```(?:json)?\s*|\s*```$")
_RE_PALABRA_PROSA = re.compile(r"\b[a-záéíóúñàèçäöüß]{3,}\b")  # palabras en minúscula: señal de prosa
# Caracteres de control que traen algunos PDF dentro del texto (un «\x07» antes de «Roll 1d6» en la pág. 18
# de Lankhmar): la letra los pinta como un rombo. Se quitan antes de pedir la traducción, también
# escritos como «\u0007» dentro del JSON de los lotes; los saltos de línea y tabuladores se quedan.
_RE_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\\u00(?:0[0-8bcefBCEF]|1[0-9a-fA-F]|7[fF])")


def sin_control(texto: str) -> str:
    return _RE_CONTROL.sub("", texto) if texto else texto


# Ligaduras tipográficas («ﬁ» de «Modiﬁer» es un solo carácter): el modelo las copia al traducir y la
# letra del original recortada no las suele tener («Modi cador»). Se escriben como letras sueltas.
_LIGADURAS = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
                            "\ufb05": "st", "\ufb06": "st"})


def sin_ligaduras(texto: str) -> str:
    return texto.translate(_LIGADURAS) if texto else texto


_RE_MAYUSCULAS = re.compile(r"\b[A-ZÁÉÍÓÚÑÀÈÇÄÖÜ]{4,}\b")  # «LANGUAGES OF NEHWON»: un título, no un nombre
_RE_CABECERA = re.compile(r"^[A-ZÁÉÍÓÚ][a-záéíóúñ]{2,}\.?\s+[\dIVXLC]")  # «Page 8», «Table 4-3», «Chapter IV»


def _no_hace_falta_traducir(texto: str) -> bool:
    """¿Es un texto que puede quedarse igual (nombres, números, códigos: «Fafhrd», «1d6», «DC 15»)? Un
    título en mayúsculas o una cabecera «Page 8» que vuelven igual son un descuido del modelo: merecen
    la segunda oportunidad que les da BabelDOC."""
    return (not _RE_PALABRA_PROSA.search(texto) and not _RE_MAYUSCULAS.search(texto)
            and not _RE_CABECERA.match(texto))


# ─── Arreglos de la salida del modelo ─────────────────────────────────────────────────────────
# Algunas letras de título (versalitas como la «Duvall» de Goodman Games) guardan unas letras como
# mayúsculas y otras como minúsculas: el PDF dice «The OpenIng GambIt» aunque se vea «THE OPENING
# GAMBIT». El modelo imita ese patrón al traducir («El gamBIto InIcIal»), así que esos textos se
# devuelven en mayúsculas, que es como se ven en el original.
_RE_MARCAS = re.compile(r"(<[^>]*>|\{v\d+\}|&\w+;)")
_RE_PALABRA_LETRAS = re.compile(r"[^\W\d_]+")
_PREFIJOS_MIXTOS = {"mc", "mac", "o", "d", "l", "de", "di", "du", "la", "le", "van", "von"}  # McLeod, DeVries…
# «an- ticipando»: el guion de partir una palabra que venía en el texto del PDF y el modelo copió.
_MINUSCULA = "a-záéíóúñüàèìòùçäëïöâêîôûß"
_RE_GUION_ROTO = re.compile(rf"(?<=[{_MINUSCULA}])- (?=([{_MINUSCULA}]+))")
_CONJUNCIONES = {"y", "e", "o", "u", "ni", "and", "or", "und", "oder", "et", "ou", "ed", "and/or"}


def _palabra_mezclada(palabra: str) -> bool:
    """«OpenIng», «LeveL», «gamBIto»: una minúscula seguida de una mayúscula que no es un apellido."""
    if palabra.isupper() or palabra.islower() or len(palabra) < 2:
        return False
    return any(palabra[i].isupper() and palabra[i - 1].islower() and palabra[:i].lower() not in _PREFIJOS_MIXTOS
               for i in range(1, len(palabra)))


def mayusculas_mezcladas(texto: str) -> bool:
    """¿Viene el texto de una letra de versalitas con mayúsculas y minúsculas mezcladas al azar?"""
    palabras = _RE_PALABRA_LETRAS.findall(_RE_MARCAS.sub(" ", texto or ""))
    raras = sum(1 for p in palabras if _palabra_mezclada(p))
    return bool(palabras) and (raras >= 3 or (raras >= 1 and raras / len(palabras) >= 0.25))


def _en_mayusculas(texto: str) -> str:
    """Mayúsculas fuera de las marcas de BabelDOC ({v1}, <style id='1'>, entidades)."""
    return "".join(t if _RE_MARCAS.fullmatch(t) else t.upper() for t in _RE_MARCAS.split(texto))


def _sin_guiones_rotos(texto: str) -> str:
    def unir(m: re.Match) -> str:
        return "- " if m.group(1) in _CONJUNCIONES else ""

    return _RE_GUION_ROTO.sub(unir, texto)


# BabelDOC pierde el espacio del salto de línea cuando la línea siguiente empieza con otro estilo:
# envía «not from<style id='1'>holy smite</style>» y el texto salía «fromholy smite».
_RE_PEGADO_ABRE = re.compile(r"(?<=[^\W\d_])(<style id='?\w+'?>)(?=[^\W\d_])")
_RE_PEGADO_CIERRA = re.compile(r"(?<=[^\W\d_])(</style>)(?=[^\W\d_])")


def _separar_etiquetas(entrada: str, salida: str) -> str:
    if _RE_PEGADO_ABRE.search(entrada):
        salida = _RE_PEGADO_ABRE.sub(r" \1", salida)
    if _RE_PEGADO_CIERRA.search(entrada):
        salida = _RE_PEGADO_CIERRA.sub(r"\1 ", salida)
    return salida


def arreglar_salida(entrada: str, salida: str) -> str:
    """Corrige en la traducción dos rastros del PDF que el modelo imita: mayúsculas mezcladas y guiones
    de partir palabras («an- ticipando»). Solo actúa si el texto original los traía."""
    if not salida:
        return salida
    if mayusculas_mezcladas(entrada):
        salida = _en_mayusculas(salida)
    if _RE_GUION_ROTO.search(entrada or ""):
        salida = _sin_guiones_rotos(salida)
    return _separar_etiquetas(entrada or "", salida)


_RE_ESTILO = re.compile(r"<style id='?(\w+)'?>")
etiquetas_perdidas = 0  # traducciones devueltas sin las etiquetas de negrita/cursiva del original (para el registro)


def _anotar_etiquetas_perdidas(entradas: dict[str, str], datos: list) -> None:
    """Cuenta (y apunta en el registro) las traducciones que perdieron alguna <style id='N'>: así se
    pierde la negrita o la cursiva de esas palabras."""
    global etiquetas_perdidas
    for d in datos:
        if not isinstance(d, dict) or not isinstance(d.get("output"), str):
            continue
        faltan = set(_RE_ESTILO.findall(entradas.get(str(d.get("id")), ""))) - set(_RE_ESTILO.findall(d["output"]))
        if faltan:
            etiquetas_perdidas += 1
            log.info("El modelo devolvió un texto sin %d etiqueta(s) de estilo (negrita/cursiva): %.60r",
                     len(faltan), d["output"])


def arreglar_respuesta_lote(prompt: str, respuesta: str) -> str:
    """`arreglar_salida` en cada elemento de la respuesta JSON de un lote de BabelDOC."""
    lote = desmontar(prompt)
    if lote is None:
        return respuesta
    entradas = {str(e.get("id")): str(e.get("input", "")) for e in lote.entradas}
    try:
        datos = json.loads(_RE_VALLA.sub("", respuesta.strip()))
    except (ValueError, TypeError):
        return respuesta
    if not isinstance(datos, list):
        return respuesta
    cambiado = False
    _anotar_etiquetas_perdidas(entradas, datos)
    for d in datos:
        if isinstance(d, dict) and isinstance(d.get("output"), str) and str(d.get("id")) in entradas:
            nuevo = arreglar_salida(entradas[str(d.get("id"))], d["output"])
            if nuevo != d["output"]:
                d["output"], cambiado = nuevo, True
    return json.dumps(datos, ensure_ascii=False) if cambiado else respuesta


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

                raise TraduccionCancelada("Cancelado mientras se esperaba la petición conjunta")
        if pendiente.error is not None:
            raise pendiente.error
        assert pendiente.respuesta is not None
        return pendiente.respuesta

    @staticmethod
    def es_definitivo(exc: BaseException) -> bool:
        """Errores que no se arreglan reenviando por separado: cancelación, cuota agotada o clave
        no válida en todos los modelos de la cadena (el traductor ya probó los de respaldo)."""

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



# ─── traductor_llm ─────────────────────────────────────────────────────────────────────────────

class TraduccionCancelada(Exception):
    """El usuario ha cancelado o un error fatal ha detenido el trabajo."""


class LimitadorRPM:
    """Ventana deslizante de 60 s: como mucho `rpm` peticiones por minuto (0 = sin límite)."""

    def __init__(self, rpm: int) -> None:
        self.rpm = max(0, int(rpm))
        self._marcas: deque[float] = deque()
        self._lock = threading.Lock()

    def reducir(self) -> int:
        """Baja el ritmo un 25 % tras un «demasiadas peticiones» (mínimo 1/min)."""
        with self._lock:
            self.rpm = 30 if self.rpm <= 0 else max(1, int(self.rpm * 0.75))
            return self.rpm

    def esperar_turno(self, parar: threading.Event) -> None:
        if self.rpm <= 0:
            return
        while True:
            with self._lock:
                ahora = time.monotonic()
                while self._marcas and ahora - self._marcas[0] >= 60:
                    self._marcas.popleft()
                if len(self._marcas) < self.rpm:
                    self._marcas.append(ahora)
                    return
                espera = 60 - (ahora - self._marcas[0]) + 0.05
            if parar.wait(min(espera, 1.0)):
                raise TraduccionCancelada("Cancelado mientras esperaba turno")


class Freno:
    """Pausa común ante errores pasajeros y una sola petición en vuelo mientras dura la racha."""

    PASOS = (5.0, 10.0, 20.0, 40.0, 60.0, 90.0, 120.0)

    def __init__(self, concurrencia: int = 4, max_fallos: int = 6) -> None:
        self.concurrencia = max(1, int(concurrencia))
        self.max_fallos = max_fallos
        self._cond = threading.Condition()
        self._en_vuelo = 0
        self.fallos = 0  # fallos seguidos (0 = todo normal)
        self._hasta = 0.0
        self._desde: float | None = None  # inicio de la racha de fallos
        self._generacion = 0  # sube en cada pausa: un fallo de algo enviado antes no la alarga otra vez

    def entrar(self, parar: threading.Event, al_pausar: Callable[[float, int], None] | None = None) -> int:
        """Espera turno (fin de la pausa y hueco libre). Devuelve la generación con la que se envía."""
        with self._cond:
            while True:
                if parar.is_set():
                    raise TraduccionCancelada("Cancelado mientras esperaba turno")
                ahora = time.monotonic()
                limite = 1 if self.fallos else self.concurrencia
                if ahora >= self._hasta and self._en_vuelo < limite:
                    self._en_vuelo += 1
                    return self._generacion
                if al_pausar is not None and self.fallos and self._hasta > ahora:
                    al_pausar(self._hasta - ahora, self.fallos)
                self._cond.wait(min(max(0.05, self._hasta - ahora), 0.5))

    def salir(self, generacion: int, resultado: bool | None, espera_sugerida: float | None = None) -> None:
        """`resultado`: True = bien (se acaba la racha), False = fallo pasajero (pausa), None = otro error."""
        with self._cond:
            self._en_vuelo = max(0, self._en_vuelo - 1)
            if resultado is True:
                self.fallos, self._desde = 0, None
            elif resultado is False and generacion == self._generacion:
                ahora = time.monotonic()
                self._desde = self._desde if self._desde is not None else ahora
                paso = self.PASOS[min(self.fallos, len(self.PASOS) - 1)]
                self.fallos += 1
                self._generacion += 1
                self._hasta = ahora + max(paso, min(espera_sugerida or 0.0, 300.0)) * random.uniform(0.9, 1.2)
            self._cond.notify_all()

    @property
    def pausa_restante(self) -> float:
        return max(0.0, self._hasta - time.monotonic())

    def agotado(self) -> bool:
        """¿La racha ha llegado a `max_fallos` fallos seguidos? (Los de peticiones enviadas a la vez cuentan como uno.)"""
        return self.fallos >= self.max_fallos

    def reiniciar(self) -> None:
        with self._cond:
            self.fallos, self._desde, self._hasta = 0, None, 0.0
            self._generacion += 1
            self._cond.notify_all()


class ErrorSaturacion(ErrorProveedor):
    """El servicio no ha respondido tras varios intentos seguidos: el trabajo se pausa y sigue solo más tarde."""

    cambiar_de_modelo = True  # merece la pena probar otro modelo; y no se reenvía nada por separado

    mensaje_usuario = N_("El servicio de IA está saturado desde hace un rato (no es tu cuota). Lo traducido está "
                         "guardado y la traducción seguirá sola en unos minutos.")


@dataclass
class Metricas:
    llamadas_api: int = 0
    llamadas_ok: int = 0
    reintentos: int = 0
    errores: int = 0
    saturaciones: int = 0  # respuestas «servicio saturado» / «demasiadas peticiones»
    sin_cambios_evitadas: int = 0  # peticiones sueltas contestadas en local (ver `_sin_cambios`)
    tokens_entrada: int = 0
    tokens_razonamiento: int = 0
    tokens_salida: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def sumar(self, **valores: int) -> None:
        with self._lock:
            for k, v in valores.items():
                setattr(self, k, getattr(self, k) + v)

    def como_dict(self) -> dict[str, int]:
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}


class TraductorRolLLM(BaseTranslator):
    """Adaptador BabelDOC → `ClienteLLM`."""

    name = "rol-llm"  # máx. 20 caracteres (limitación de la caché de BabelDOC)
    MAX_INTENTOS = 6  # para errores que no son de saturación (respuestas raras, red caída…)
    ESPERA_MAXIMA = 90.0
    INTENTOS_SATURACION = 6  # fallos seguidos por saturación (≈ 4 min de espera en total): otro modelo o pausa
    AVISAR_TRAS = 10.0  # segundos sin respuesta a una petición propia antes de decir que se está esperando

    def __init__(
        self,
        cliente: ClienteLLM | list[ClienteLLM],
        prompt_sistema: str,
        lang_in: str,
        lang_out: str = "es",
        rpm: int = 0,
        ignore_cache: bool = False,
        parar: threading.Event | None = None,
        al_cambiar_modelo: Callable[[str], None] | None = None,
        lotes_por_peticion: int = 1,
        concurrencia: int = 4,
        al_esperar: Callable[[str], None] | None = None,
        indice_respaldo: int | None = None,
    ) -> None:
        super().__init__(lang_in, lang_out, ignore_cache)
        self.indice_respaldo = indice_respaldo  # posición en la cadena del modelo de respaldo de Ajustes (None = no hay)
        self.lang_out_pylore = lang_out  # BaseTranslator puede normalizar lang_out; el prompt usa nuestro código
        self.clientes: list[ClienteLLM] = list(cliente) if isinstance(cliente, list) else [cliente]
        if not self.clientes:
            raise ValueError("Hace falta al menos un modelo")
        self._indice = 0
        self._lock_cadena = threading.Lock()
        self.al_cambiar_modelo = al_cambiar_modelo
        self.al_esperar = al_esperar  # aviso de por qué no se avanza; "" lo quita
        self._aviso_espera = ""
        self.cambios_de_modelo: list[str] = []
        cliente = self.clientes[0]
        self.model = cliente.modelo
        self.prompt_sistema = prompt_sistema
        # (original, traducción) del glosario. BabelDOC lleva el suyo en sus lotes; esto es para las
        # peticiones propias de PyLore.
        self.terminos: list[tuple[str, str]] = []
        self.limitador = LimitadorRPM(rpm)
        self.freno = Freno(concurrencia, self.INTENTOS_SATURACION)
        self.parar = parar or threading.Event()
        self.metricas = Metricas()
        # Textos que el modelo devolvió IGUALES dentro de un lote (nombres, títulos de obras, créditos,
        # índices, celdas con números…). BabelDOC toma «salida = entrada» como fallo y vuelve a pedir
        # cada uno por separado, a veces varias veces: esas peticiones se contestan aquí sin gastar.
        self._sin_cambios: set[str] = set()
        self.error_fatal: ErrorProveedor | None = None
        self.agrupador = (
            AgrupadorLotes(lambda p: self._llamar(p, sistema=None, formato_json=True), max_lotes=lotes_por_peticion,
                           max_caracteres=1500 * lotes_por_peticion, parar=self.parar)
            if lotes_por_peticion > 1 else None
        )
        # Contadores que BabelDOC lee para su resumen de tokens.
        self.token_count = AtomicInteger()
        self.prompt_token_count = AtomicInteger()
        self.completion_token_count = AtomicInteger()
        self.cache_hit_prompt_token_count = AtomicInteger()
        # Todo lo que cambia el resultado invalida la caché (se usa el modelo principal: lo
        # traducido por un modelo de respaldo también se aprovecha en la siguiente ejecución).
        for clave, valor in cliente.parametros_cache().items():
            self.add_cache_impact_parameters(clave, valor)
        huella = hashlib.sha256(prompt_sistema.encode("utf-8")).hexdigest()[:16]
        self.add_cache_impact_parameters("prompt_sistema", huella)

    # --- Marcadores: mismo formato que el traductor OpenAI de BabelDOC (probado con LLMs) ---
    def get_formular_placeholder(self, placeholder_id: int | str):
        return "{v" + str(placeholder_id) + "}", f"{{\\s*v\\s*{placeholder_id}\\s*}}"

    def get_rich_text_left_placeholder(self, placeholder_id: int | str):
        return (
            f"<style id='{placeholder_id}'>",
            f"<\\s*style\\s*id\\s*=\\s*'\\s*{placeholder_id}\\s*'\\s*>",
        )

    def get_rich_text_right_placeholder(self, placeholder_id: int | str):
        return "</style>", r"<\s*\/\s*style\s*>"

    # --- Cadena de modelos --------------------------------------------------------------
    @property
    def cliente(self) -> ClienteLLM:
        return self.clientes[self._indice]

    @staticmethod
    def etiqueta(cliente: ClienteLLM) -> str:
        return getattr(cliente, "etiqueta", cliente.modelo)

    @property
    def modelo_actual(self) -> str:
        return self.etiqueta(self.cliente)

    def cambiar_al_respaldo(self) -> str:
        """Pasa ya al modelo de respaldo de Ajustes (botón del usuario cuando el actual no responde).
        Devuelve el aviso del cambio; ValueError con el motivo (texto marcado para el catálogo) si no se puede."""
        with self._lock_cadena:
            destino = self.indice_respaldo
            if destino is None or destino >= len(self.clientes):
                raise ValueError(N_("No hay ningún modelo de respaldo configurado: añade uno en Ajustes antes de poder cambiar de modelo."))
            if self._indice >= destino:
                raise ValueError(N_("Ya se está usando el modelo de respaldo."))
            fallido = self.cliente
            self._indice = destino
            texto = tr("«{fallido}» no contestaba; has cambiado a «{siguiente}».", fallido=self.etiqueta(fallido),
                       siguiente=self.etiqueta(self.cliente))
            self.cambios_de_modelo.append(texto)
        log.warning(texto)
        self.freno.reiniciar()  # las peticiones en espera salen ya, con el modelo nuevo
        self._avisar_espera("")
        if self.al_cambiar_modelo:
            try:
                self.al_cambiar_modelo(texto)
            except Exception:  # noqa: BLE001
                log.exception("Error notificando el cambio de modelo")
        return texto

    def _pasar_al_siguiente(self, fallido: ClienteLLM, exc: ErrorProveedor) -> bool:
        """Cambia al siguiente modelo de respaldo. True si hay otro modelo con el que seguir."""
        with self._lock_cadena:
            if self.cliente is not fallido:
                return True  # otro hilo ya cambió de modelo
            if self._indice + 1 >= len(self.clientes):
                return False
            self._indice += 1
            # Gemini cuenta la cuota gratuita por modelo: si se cambia a otro del mismo proveedor, se
            # aclara que no es «la misma cuota» (el siguiente tiene su propio límite diario).
            mismo = getattr(fallido, "proveedor_id", None) == getattr(self.cliente, "proveedor_id", None)
            if mismo and isinstance(exc, ErrorCuotaAgotada):
                plantilla = N_("«{fallido}» {motivo}; se continúa con «{siguiente}», que tiene su propio límite diario.")
            else:
                plantilla = N_("«{fallido}» {motivo}; se continúa con «{siguiente}».")
            texto = tr(plantilla, fallido=self.etiqueta(fallido), motivo=tr(motivo_legible(exc)),
                       siguiente=self.etiqueta(self.cliente))
            self.cambios_de_modelo.append(texto)
        log.warning(texto)
        if self.al_cambiar_modelo:
            try:
                self.al_cambiar_modelo(texto)
            except Exception:  # noqa: BLE001
                log.exception("Error notificando el cambio de modelo")
        return True

    # --- Llamadas -----------------------------------------------------------------------
    def _avisar_espera(self, texto: str) -> None:
        if self.al_esperar is None or texto == self._aviso_espera:
            return
        self._aviso_espera = texto
        try:
            self.al_esperar(texto)
        except Exception:  # noqa: BLE001 - un aviso no puede parar la traducción
            log.exception("Error avisando de la espera")

    def _avisar_pausa(self, segundos: float, fallos: int) -> None:
        self._avisar_espera(tr("El servicio de IA no responde o está saturado: se reintenta en {s} s (van {n} fallos seguidos).",
                               s=int(segundos) + 1, n=fallos))

    def _generar_cancelable(self, cliente: ClienteLLM, prompt: str, sistema: str | None, formato_json: bool,
                            avisar: bool = False):
        """Espera la respuesta sin bloquear la cancelación.

        Si el usuario cancela (o otra petición sufre un error fatal) mientras una petición está
        en vuelo, se deja de esperar al momento; esa respuesta se descarta cuando llegue.
        """
        resultado: dict = {}
        hecho = threading.Event()

        def objetivo() -> None:
            try:
                resultado["r"] = cliente.generar(prompt, sistema=sistema, formato_json=formato_json)
            except BaseException as exc:  # noqa: BLE001 - se relanza en el hilo que espera
                resultado["e"] = exc
            finally:
                hecho.set()

        threading.Thread(target=objetivo, name="peticion-llm", daemon=True).start()
        inicio = time.monotonic()
        while not hecho.wait(0.25):
            if avisar and (llevan := time.monotonic() - inicio) >= self.AVISAR_TRAS:
                self._avisar_espera(tr("Esperando la respuesta de la IA: {s} s.", s=int(llevan)))
            if self.parar.is_set() or self.error_fatal is not None:
                raise TraduccionCancelada("Cancelado con una petición en curso")
        if "e" in resultado:
            raise resultado["e"]
        return resultado["r"]

    def _llamar(self, prompt: str, sistema: str | None, formato_json: bool, avisar: bool = False) -> str:
        if self.error_fatal is not None or self.parar.is_set():
            raise TraduccionCancelada(str(self.error_fatal or "Cancelado"))

        intento = 0
        while True:
            cliente = self.cliente
            generacion = self.freno.entrar(self.parar, self._avisar_pausa)
            try:
                self.limitador.esperar_turno(self.parar)
            except BaseException:
                self.freno.salir(generacion, None)
                raise
            self.metricas.sumar(llamadas_api=1)
            try:
                r = self._generar_cancelable(cliente, prompt, sistema, formato_json, avisar)
            except ErrorContenidoBloqueado:
                self.freno.salir(generacion, None)
                self.metricas.sumar(errores=1)
                usage.registrar(getattr(cliente, "proveedor_id", ""), cliente.modelo, correcta=False, tipo_error="bloqueo")
                raise
            except ErrorProveedor as exc:
                pasajero = isinstance(exc, (ErrorLimiteTemporal, ErrorServicio))
                self.freno.salir(generacion, False if pasajero else None, getattr(exc, "espera_sugerida", None))
                self.metricas.sumar(errores=1, saturaciones=1 if pasajero else 0)
                usage.registrar(getattr(cliente, "proveedor_id", ""), cliente.modelo, correcta=False,
                                  tipo_error=tipo_de_error(exc))
                if isinstance(exc, ErrorCuotaAgotada) and not getattr(exc, "permanente", False):
                    usage.guardar_limite(getattr(cliente, "proveedor_id", ""), cliente.modelo,
                                           getattr(exc, "limite_diario", None))
                if not exc.reintentable:
                    if exc.cambiar_de_modelo and self._pasar_al_siguiente(cliente, exc):
                        intento = 0
                        continue
                    self.error_fatal = exc
                    log.error("Error no recuperable del proveedor: %s", exc)
                    raise
                if isinstance(exc, ErrorLimiteTemporal) and self.limitador.rpm != 1:
                    log.info("Ritmo reducido a %d peticiones/minuto.", self.limitador.reducir())
                if pasajero:
                    # Saturación: se espera lo que diga el freno (común a todos los hilos), sin tope de
                    # intentos; solo si dura demasiado se cambia de modelo o se pausa el trabajo.
                    if self.freno.agotado():
                        saturado = ErrorSaturacion(str(exc))
                        if self._pasar_al_siguiente(cliente, saturado):
                            self.freno.reiniciar()
                            continue
                        self.error_fatal = saturado
                        log.error("Servicio saturado tras %d intentos seguidos: se pausa el trabajo.", self.INTENTOS_SATURACION)
                        raise saturado from exc
                    self.metricas.sumar(reintentos=1)
                    log.warning("%s: servicio saturado (racha %d). Todas las peticiones esperan %.0f s.",
                                type(exc).__name__, self.freno.fallos, self.freno.pausa_restante)
                    continue
                intento += 1
                self._avisar_espera(tr("El servicio de IA ha fallado: se reintenta (intento {n} de {m}).", n=intento, m=self.MAX_INTENTOS))
                if intento >= self.MAX_INTENTOS:
                    if self._pasar_al_siguiente(cliente, exc):  # agotados los intentos, se prueba con el siguiente modelo
                        intento = 0
                        continue
                    raise
                espera = getattr(exc, "espera_sugerida", None) or min(self.ESPERA_MAXIMA, 2 ** intento)
                espera = min(self.ESPERA_MAXIMA, espera) * random.uniform(0.85, 1.25)
                self.metricas.sumar(reintentos=1)
                log.warning(
                    "%s (intento %d/%d). Reintento en %.1f s.", type(exc).__name__, intento, self.MAX_INTENTOS, espera
                )
                if self.parar.wait(espera):
                    raise TraduccionCancelada("Cancelado durante la espera de reintento") from exc
                continue
            except BaseException:
                self.freno.salir(generacion, None)
                raise

            self.freno.salir(generacion, True)
            self._avisar_espera("")
            usage.registrar(getattr(cliente, "proveedor_id", ""), cliente.modelo, correcta=True,
                              tokens_entrada=r.tokens_entrada, tokens_razonamiento=r.tokens_razonamiento,
                              tokens_salida=r.tokens_salida)
            self.metricas.sumar(
                llamadas_ok=1,
                tokens_entrada=r.tokens_entrada,
                tokens_razonamiento=r.tokens_razonamiento,
                tokens_salida=r.tokens_salida,
            )
            self.prompt_token_count.inc(r.tokens_entrada)
            self.completion_token_count.inc(r.tokens_salida + r.tokens_razonamiento)
            self.token_count.inc(r.tokens_entrada + r.tokens_salida + r.tokens_razonamiento)
            if r.tokens_cache:
                self.cache_hit_prompt_token_count.inc(r.tokens_cache)
            return sin_ligaduras(r.texto)

    def traducir_aparte(self, prompt: str) -> str:
        """Petición propia de PyLore (no de BabelDOC), con las mismas reglas, ritmo, reintentos,
        respaldo y contador de consumo. Responde en JSON."""
        return self._llamar(prompt, sistema=self.prompt_sistema + self._glosario_para(prompt), formato_json=True, avisar=True)

    def _glosario_para(self, prompt: str) -> str:
        """Los términos del glosario que salen en la petición (también en plural), para añadir a las reglas."""
        presentes = [f"- {original} => {traduccion}" for original, traduccion in self.terminos
                     if re.search(rf"(?<!\w){re.escape(original)}(?:e?s)?(?!\w)", prompt, re.IGNORECASE)]
        if not presentes:
            return ""
        return "\n\nGlossary: always use these translations, adapting number and gender as needed:\n" + "\n".join(presentes)

    def do_llm_translate(self, text, rate_limit_params: dict | None = None):
        if text is None:  # sonda de BabelDOC: «sí, soy un traductor LLM»
            return None
        # BabelDOC ya incluye nuestro prompt de sistema (custom_system_prompt) en `text`.
        text = sin_control(text)
        json_pedido = bool(rate_limit_params and rate_limit_params.get("request_json_mode"))
        if json_pedido:
            respuesta = self.agrupador.traducir(text) if self.agrupador is not None else self._llamar(text, sistema=None, formato_json=True)
            respuesta = arreglar_respuesta_lote(text, respuesta)
            self._anotar_sin_cambios(text, respuesta)
            return respuesta
        suelto = self._parrafo_suelto(text)
        if suelto is not None and suelto.strip() in self._sin_cambios:
            self.metricas.sin_cambios_evitadas += 1
            return suelto
        respuesta = self._llamar(text, sistema=None, formato_json=False)
        return arreglar_salida(suelto, respuesta) if suelto is not None else respuesta

    MARCA_SUELTO = "Now translate the following text:"

    @classmethod
    def _parrafo_suelto(cls, prompt: str) -> str | None:
        """Texto de una petición de un solo párrafo de BabelDOC (lo que va tras su marca final)."""
        if prompt.count(cls.MARCA_SUELTO) != 1:
            return None
        return prompt.split(cls.MARCA_SUELTO, 1)[1].lstrip("\n")

    def _anotar_sin_cambios(self, prompt: str, respuesta: str) -> None:
        lote = desmontar(prompt)
        if lote is None:
            return
        try:
            salidas = {d["id"]: d["output"] for d in json.loads(_RE_VALLA.sub("", respuesta.strip()))
                       if isinstance(d, dict) and isinstance(d.get("output"), str)}
        except (ValueError, TypeError, KeyError):
            return
        for e in lote.entradas:
            entrada = str(e.get("input", "")).strip()
            # Solo nombres, números y códigos (ver `_no_hace_falta_traducir`).
            if entrada and _no_hace_falta_traducir(entrada) and salidas.get(e.get("id"), "").strip() == entrada:
                self._sin_cambios.add(entrada)

    def metricas_completas(self) -> dict[str, int]:
        datos = self.metricas.como_dict()
        if self.agrupador is not None:
            e = self.agrupador.estadisticas
            datos |= {"peticiones_conjuntas": e.peticiones, "lotes_agrupados": e.lotes, "lotes_reenviados": e.sueltos}
        return datos

    def do_translate(self, text, rate_limit_params: dict | None = None) -> str:
        """Ruta sencilla (un párrafo suelto). BabelDOC la usa como reserva."""
        from ..prompt import prompt_parrafo

        text = sin_control(text)
        if text and text.strip() in self._sin_cambios:
            self.metricas.sin_cambios_evitadas += 1
            return text
        return arreglar_salida(text, self._llamar(prompt_parrafo(self.lang_out_pylore, text), sistema=self.prompt_sistema, formato_json=False))

    def __del__(self):  # BaseTranslator escribe en el log al destruirse; no hace falta aquí
        pass
