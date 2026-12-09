"""Proveedor OpenAI (ChatGPT) con API key, usando el SDK oficial `openai` y la Responses API.

- El razonamiento se controla con `reasoning.effort`. Si el modelo elegido no admite
  razonamiento, se repite la petición sin ese parámetro y se recuerda para las siguientes.
- `insufficient_quota` (saldo o cuota agotados) es fatal: pasa al siguiente modelo de respaldo.
"""

from __future__ import annotations

import logging
import re
import threading

from .. import registro
from ..textos import N_
from .base import (
    ClienteLLM,
    Credenciales,
    ErrorContenidoBloqueado,
    ErrorCredenciales,
    ErrorCuotaAgotada,
    ErrorLimiteTemporal,
    ErrorPeticion,
    ErrorProveedor,
    ErrorRespuestaIncompleta,
    ErrorServicio,
    InfoProveedor,
    Proveedor,
    RespuestaLLM,
    TipoCredencial,
)

log = logging.getLogger("pylore.proveedores.openai")

_EXCLUIR = re.compile(r"audio|realtime|transcribe|tts|whisper|embedding|image|dall-e|moderation|search|computer|codex|davinci|babbage|instruct")


def traducir_error(exc: Exception) -> ErrorProveedor:
    import openai

    if isinstance(exc, ErrorProveedor):
        return exc
    detalle = registro.ocultar_secretos(f"{type(exc).__name__}: {exc}")[:2000]
    codigo = getattr(exc, "code", None) or ""
    if isinstance(exc, openai.RateLimitError):
        if codigo == "insufficient_quota" or "insufficient_quota" in detalle:
            return ErrorCuotaAgotada(
                detalle,
                N_("Tu cuenta de OpenAI no tiene saldo o ha agotado su cuota. Revisa la facturación en "
                "platform.openai.com o elige otro modelo en Ajustes."),
            )
        espera = None
        try:
            espera = float(exc.response.headers.get("retry-after", "") or 0) or None
        except (AttributeError, ValueError):
            pass
        return ErrorLimiteTemporal(detalle, espera)
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return ErrorCredenciales(detalle)
    if isinstance(exc, openai.NotFoundError):
        return ErrorPeticion(detalle, N_("El modelo indicado no existe o tu clave no tiene acceso a él. Revisa Ajustes."))
    if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError)):
        return ErrorServicio(detalle)
    if isinstance(exc, openai.APIStatusError):
        if exc.status_code >= 500:
            return ErrorServicio(detalle)
        return ErrorPeticion(detalle)
    return ErrorServicio(detalle)


class ClienteOpenAI(ClienteLLM):
    def __init__(self, api_key: str, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120) -> None:
        import openai

        self._openai = openai
        self.modelo = modelo
        self.nivel_razonamiento = nivel_razonamiento
        self._sin_razonamiento = False
        self._lock = threading.Lock()
        # Los reintentos los gestiona el traductor (con límite por minuto y cancelación).
        self._cliente = openai.OpenAI(api_key=api_key, timeout=float(timeout_s), max_retries=0)

    def parametros_cache(self) -> dict[str, str]:
        return {"modelo": self.modelo, "reasoning_effort": self.nivel_razonamiento or ""}

    def generar(self, prompt: str, sistema: str | None = None, formato_json: bool = False) -> RespuestaLLM:
        opciones: dict = {"model": self.modelo, "input": prompt, "store": False}
        if sistema:
            opciones["instructions"] = sistema
        if formato_json:
            opciones["text"] = {"format": {"type": "json_object"}}
        if self.nivel_razonamiento and not self._sin_razonamiento:
            opciones["reasoning"] = {"effort": self.nivel_razonamiento}
        try:
            r = self._cliente.responses.create(**opciones)
        except self._openai.BadRequestError as exc:
            texto = str(exc).lower()
            if "reasoning" in opciones and ("reasoning" in texto or "effort" in texto):
                # Modelo sin razonamiento configurable: se recuerda y se repite sin el parámetro.
                with self._lock:
                    self._sin_razonamiento = True
                log.info("El modelo %s no admite reasoning.effort; se usará sin él.", self.modelo)
                return self.generar(prompt, sistema, formato_json)
            raise traducir_error(exc) from exc
        except Exception as exc:  # noqa: BLE001
            raise traducir_error(exc) from exc

        if r.status == "incomplete":
            motivo = getattr(r.incomplete_details, "reason", "") if r.incomplete_details else ""
            if motivo == "content_filter":
                raise ErrorContenidoBloqueado(f"incomplete: {motivo}")
            raise ErrorRespuestaIncompleta(f"incomplete: {motivo}")
        texto = r.output_text
        if not texto:
            raise ErrorServicio(f"Respuesta vacía (status={r.status})")
        u = r.usage
        razonamiento = 0
        if u is not None and u.output_tokens_details is not None:
            razonamiento = getattr(u.output_tokens_details, "reasoning_tokens", 0) or 0
        return RespuestaLLM(
            texto=texto.strip(),
            tokens_entrada=u.input_tokens if u else 0,
            tokens_razonamiento=razonamiento,
            tokens_salida=(u.output_tokens - razonamiento) if u else 0,
        )


class ProveedorOpenAI(Proveedor):
    info = InfoProveedor(
        id="openai",
        nombre="OpenAI (ChatGPT)",
        tipos_credencial=(TipoCredencial.API_KEY,),
        niveles_razonamiento=("low", "medium", "high"),
        patrones_ligero=("nano", "mini"),  # sin reserva fija: se elige de la lista real de modelos
        url_claves="https://platform.openai.com/api-keys",
        pista_clave=N_("Empieza por «sk-…»"),
        ayuda=(
            N_("Crea una clave en la plataforma de OpenAI. La API se paga aparte de la suscripción "
            "de ChatGPT: necesitas saldo en platform.openai.com.")
        ),
    )

    def crear_cliente(
        self, credenciales: Credenciales, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120
    ) -> ClienteLLM:
        if not credenciales or not credenciales.secreto:
            raise ErrorCredenciales(N_("Falta la clave de OpenAI"))
        return ClienteOpenAI(credenciales.secreto.revelar(), modelo, self.nivel_admitido(nivel_razonamiento), timeout_s)

    def listar_modelos(self, credenciales: Credenciales) -> list[str]:
        import openai

        cliente = openai.OpenAI(api_key=credenciales.secreto.revelar(), timeout=30.0, max_retries=1)
        try:
            ids = [m.id for m in cliente.models.list()]
        except Exception as exc:  # noqa: BLE001
            raise traducir_error(exc) from exc
        texto = [i for i in ids if re.match(r"(gpt-|o\d)", i) and not _EXCLUIR.search(i)]
        # Primero los nombres «limpios» (sin fecha), los más recientes delante.
        return sorted(set(texto), key=lambda n: (bool(re.search(r"\d{4}-\d{2}-\d{2}", n)), [-ord(c) for c in n]))
