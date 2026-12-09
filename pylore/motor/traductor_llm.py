"""Traductor para BabelDOC que usa la capa de proveedores (hoy: Gemini con google-genai).

- Limita peticiones por minuto (las cuotas del plan gratuito son por minuto y por día).
- Errores pasajeros (servicio saturado 503, 429 por minuto, red): un FRENO común para todos los
  hilos. Al primer fallo todos esperan juntos (5 s, 10 s, 20 s… hasta 2 min) y, mientras dura la
  racha, solo sale una petición de prueba a la vez. Así un pico de demanda de Google no se convierte
  en cientos de reintentos (cada uno cuenta como petición) ni en la retraducción párrafo a párrafo
  de BabelDOC. Si la saturación dura más de `PACIENCIA_SATURACION`, se pasa al siguiente modelo o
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
import logging
import random
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from babeldoc.translator.translator import BaseTranslator
from babeldoc.utils.atomic_integer import AtomicInteger

from .. import consumo
from ..proveedores import ClienteLLM, ErrorProveedor
from ..proveedores.base import (
    ErrorContenidoBloqueado,
    ErrorCuotaAgotada,
    ErrorLimiteTemporal,
    ErrorServicio,
    motivo_legible,
    tipo_de_error,
)
from ..textos import N_, tr
from .agrupador import AgrupadorLotes

log = logging.getLogger("pylore.motor.llm")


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

    def __init__(self, concurrencia: int = 4, paciencia: float = 600.0) -> None:
        self.concurrencia = max(1, int(concurrencia))
        self.paciencia = paciencia
        self._cond = threading.Condition()
        self._en_vuelo = 0
        self.fallos = 0  # fallos seguidos (0 = todo normal)
        self._hasta = 0.0
        self._desde: float | None = None  # inicio de la racha de fallos
        self._generacion = 0  # sube en cada pausa: un fallo de algo enviado antes no la alarga otra vez

    def entrar(self, parar: threading.Event) -> int:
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
        """¿La racha de fallos dura ya más que la paciencia?"""
        return self._desde is not None and time.monotonic() - self._desde >= self.paciencia

    def reiniciar(self) -> None:
        with self._cond:
            self.fallos, self._desde, self._hasta = 0, None, 0.0
            self._generacion += 1
            self._cond.notify_all()


class ErrorSaturacion(ErrorProveedor):
    """El servicio lleva demasiado tiempo saturado: el trabajo se pausa y sigue solo más tarde."""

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
    MAX_INTENTOS = 8  # para errores que no son de saturación (respuestas raras, red caída…)
    ESPERA_MAXIMA = 90.0
    PACIENCIA_SATURACION = 600.0  # 10 min de saturación seguida: otro modelo o pausa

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
    ) -> None:
        super().__init__(lang_in, lang_out, ignore_cache)
        self.lang_out_pylore = lang_out  # BaseTranslator puede normalizar lang_out; el prompt usa nuestro código
        self.clientes: list[ClienteLLM] = list(cliente) if isinstance(cliente, list) else [cliente]
        if not self.clientes:
            raise ValueError("Hace falta al menos un modelo")
        self._indice = 0
        self._lock_cadena = threading.Lock()
        self.al_cambiar_modelo = al_cambiar_modelo
        self.cambios_de_modelo: list[str] = []
        cliente = self.clientes[0]
        self.model = cliente.modelo
        self.prompt_sistema = prompt_sistema
        self.limitador = LimitadorRPM(rpm)
        self.freno = Freno(concurrencia, self.PACIENCIA_SATURACION)
        self.parar = parar or threading.Event()
        self.metricas = Metricas()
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
    def _generar_cancelable(self, cliente: ClienteLLM, prompt: str, sistema: str | None, formato_json: bool):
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
        while not hecho.wait(0.25):
            if self.parar.is_set() or self.error_fatal is not None:
                raise TraduccionCancelada("Cancelado con una petición en curso")
        if "e" in resultado:
            raise resultado["e"]
        return resultado["r"]

    def _llamar(self, prompt: str, sistema: str | None, formato_json: bool) -> str:
        if self.error_fatal is not None or self.parar.is_set():
            raise TraduccionCancelada(str(self.error_fatal or "Cancelado"))

        intento = 0
        while True:
            cliente = self.cliente
            generacion = self.freno.entrar(self.parar)
            try:
                self.limitador.esperar_turno(self.parar)
            except BaseException:
                self.freno.salir(generacion, None)
                raise
            self.metricas.sumar(llamadas_api=1)
            try:
                r = self._generar_cancelable(cliente, prompt, sistema, formato_json)
            except ErrorContenidoBloqueado:
                self.freno.salir(generacion, None)
                self.metricas.sumar(errores=1)
                consumo.registrar(getattr(cliente, "proveedor_id", ""), cliente.modelo, correcta=False, tipo_error="bloqueo")
                raise
            except ErrorProveedor as exc:
                pasajero = isinstance(exc, (ErrorLimiteTemporal, ErrorServicio))
                self.freno.salir(generacion, False if pasajero else None, getattr(exc, "espera_sugerida", None))
                self.metricas.sumar(errores=1, saturaciones=1 if pasajero else 0)
                consumo.registrar(getattr(cliente, "proveedor_id", ""), cliente.modelo, correcta=False,
                                  tipo_error=tipo_de_error(exc))
                if isinstance(exc, ErrorCuotaAgotada) and not getattr(exc, "permanente", False):
                    consumo.guardar_limite(getattr(cliente, "proveedor_id", ""), cliente.modelo,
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
                        log.error("Servicio saturado durante %.0f min: se pausa el trabajo.", self.PACIENCIA_SATURACION / 60)
                        raise saturado from exc
                    self.metricas.sumar(reintentos=1)
                    log.warning("%s: servicio saturado (racha %d). Todas las peticiones esperan %.0f s.",
                                type(exc).__name__, self.freno.fallos, self.freno.pausa_restante)
                    continue
                intento += 1
                if intento >= self.MAX_INTENTOS:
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
            consumo.registrar(getattr(cliente, "proveedor_id", ""), cliente.modelo, correcta=True,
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
            return r.texto

    def traducir_aparte(self, prompt: str) -> str:
        """Petición propia de PyLore (no de BabelDOC), con las mismas reglas, ritmo, reintentos,
        respaldo y contador de consumo. Responde en JSON."""
        return self._llamar(prompt, sistema=self.prompt_sistema, formato_json=True)

    def do_llm_translate(self, text, rate_limit_params: dict | None = None):
        if text is None:  # sonda de BabelDOC: «sí, soy un traductor LLM»
            return None
        # BabelDOC ya incluye nuestro prompt de sistema (custom_system_prompt) en `text`.
        json_pedido = bool(rate_limit_params and rate_limit_params.get("request_json_mode"))
        if json_pedido and self.agrupador is not None:
            return self.agrupador.traducir(text)
        return self._llamar(text, sistema=None, formato_json=json_pedido)

    def metricas_completas(self) -> dict[str, int]:
        datos = self.metricas.como_dict()
        if self.agrupador is not None:
            e = self.agrupador.estadisticas
            datos |= {"peticiones_conjuntas": e.peticiones, "lotes_agrupados": e.lotes, "lotes_reenviados": e.sueltos}
        return datos

    def do_translate(self, text, rate_limit_params: dict | None = None) -> str:
        """Ruta sencilla (un párrafo suelto). BabelDOC la usa como reserva."""
        from ..prompt import prompt_parrafo

        return self._llamar(prompt_parrafo(self.lang_out_pylore, text), sistema=self.prompt_sistema, formato_json=False)

    def __del__(self):  # BaseTranslator escribe en el log al destruirse; no hace falta aquí
        pass
