"""Proveedor Anthropic (Claude) con API key de la Claude Console, usando el SDK oficial `anthropic`.

Pautas de la API vigente (Claude 4.6 y posteriores):
- El razonamiento es adaptativo; su profundidad se controla con `output_config.effort`
  (low, medium, high, xhigh). No se envían `budget_tokens` ni `temperature` (dan error 400).
- Se comprueba `stop_reason`: `refusal` (rechazo por seguridad) y `max_tokens` (respuesta cortada).
- En los modelos que lo admiten se activa el respaldo del servidor ante rechazos
  (`fallbacks: "default"`), que repite la petición con otro modelo de Claude si la rechaza.

Anthropic no permite usar el inicio de sesión de Claude.ai en apps de terceros: solo API keys.
"""

from __future__ import annotations

import logging
import re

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

log = logging.getLogger("pylore.proveedores.anthropic")

MODELO_RECOMENDADO = "claude-opus-5-5"
# Modelos con respaldo de servidor ante rechazos (beta server-side-fallback-2026-07-01).
_CON_RESPALDO = re.compile(r"^claude-(fable-5-[12]|opus-5(-5)?|sonnet-5-5)$")
BETA_RESPALDO = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000  # sin streaming; suficiente para un lote de párrafos traducidos


def traducir_error(exc: Exception) -> ErrorProveedor:
    import anthropic

    if isinstance(exc, ErrorProveedor):
        return exc
    detalle = registro.ocultar_secretos(f"{type(exc).__name__}: {exc}")[:2000]
    if isinstance(exc, anthropic.RateLimitError):
        espera = None
        try:
            espera = float(exc.response.headers.get("retry-after", "") or 0) or None
        except (AttributeError, ValueError):
            pass
        return ErrorLimiteTemporal(detalle, espera)
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return ErrorCredenciales(detalle)
    if isinstance(exc, anthropic.NotFoundError):
        return ErrorPeticion(detalle, N_("El modelo indicado no existe o tu clave no tiene acceso a él. Revisa Ajustes."))
    if isinstance(exc, anthropic.BadRequestError):
        if "credit balance" in detalle.lower() or "billing" in detalle.lower():
            return ErrorCuotaAgotada(
                detalle,
                N_("Tu cuenta de Anthropic no tiene saldo suficiente. Recarga créditos en la Claude Console "
                "o elige otro modelo en Ajustes."),
            )
        return ErrorPeticion(detalle)
    if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
        return ErrorServicio(detalle)
    if isinstance(exc, anthropic.APIStatusError):
        return ErrorServicio(detalle) if exc.status_code >= 500 else ErrorPeticion(detalle)
    return ErrorServicio(detalle)


class ClienteAnthropic(ClienteLLM):
    def __init__(self, api_key: str, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120) -> None:
        import anthropic

        self.modelo = modelo
        self.nivel_razonamiento = nivel_razonamiento
        # Los reintentos los gestiona el traductor (con límite por minuto y cancelación).
        self._cliente = anthropic.Anthropic(api_key=api_key, timeout=float(timeout_s), max_retries=0)

    def parametros_cache(self) -> dict[str, str]:
        return {"modelo": self.modelo, "effort": self.nivel_razonamiento or ""}

    def generar(self, prompt: str, sistema: str | None = None, formato_json: bool = False) -> RespuestaLLM:
        opciones: dict = {
            "model": self.modelo,
            "max_tokens": MAX_TOKENS,
            "messages": [{"role": "user", "content": prompt}],
        }
        if sistema:
            opciones["system"] = sistema
        if self.nivel_razonamiento:
            opciones["output_config"] = {"effort": self.nivel_razonamiento}
        # El formato JSON lo pide el propio prompt de BabelDOC; no se fuerza con esquema.
        try:
            if _CON_RESPALDO.match(self.modelo):
                r = self._cliente.beta.messages.create(betas=[BETA_RESPALDO], fallbacks="default", **opciones)
            else:
                r = self._cliente.messages.create(**opciones)
        except Exception as exc:  # noqa: BLE001
            raise traducir_error(exc) from exc

        if r.stop_reason == "refusal":
            categoria = getattr(getattr(r, "stop_details", None), "category", None)
            raise ErrorContenidoBloqueado(f"refusal: {categoria}")
        if r.stop_reason == "max_tokens":
            raise ErrorRespuestaIncompleta("stop_reason=max_tokens")
        texto = "".join(b.text for b in r.content if getattr(b, "type", "") == "text").strip()
        if not texto:
            raise ErrorServicio(f"Respuesta vacía (stop_reason={r.stop_reason})")
        u = r.usage
        return RespuestaLLM(
            texto=texto,
            tokens_entrada=(u.input_tokens or 0) if u else 0,
            tokens_salida=(u.output_tokens or 0) if u else 0,
            tokens_cache=(getattr(u, "cache_read_input_tokens", 0) or 0) if u else 0,
        )


class ProveedorAnthropic(Proveedor):
    info = InfoProveedor(
        id="anthropic",
        nombre="Anthropic (Claude)",
        tipos_credencial=(TipoCredencial.API_KEY,),
        modelos_sugeridos=(MODELO_RECOMENDADO, "claude-sonnet-5-5", "claude-haiku-5-5"),
        niveles_razonamiento=("low", "medium", "high", "xhigh"),
        modelo_recomendado="claude-haiku-5-5",
        modelo_ligero="claude-haiku-5-5",
        patrones_ligero=("haiku",),
        url_claves="https://platform.claude.com/settings/keys",
        pista_clave=N_("Empieza por «sk-ant-…»"),
        ayuda=(
            N_("Crea una clave en la Claude Console. La API se paga aparte de la suscripción de Claude.ai: "
            "necesitas créditos en la Console.")
        ),
    )

    def crear_cliente(
        self, credenciales: Credenciales, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120
    ) -> ClienteLLM:
        if not credenciales or not credenciales.secreto:
            raise ErrorCredenciales(N_("Falta la clave de Anthropic"))
        return ClienteAnthropic(credenciales.secreto.revelar(), modelo, self.nivel_admitido(nivel_razonamiento), timeout_s)

    def listar_modelos(self, credenciales: Credenciales) -> list[str]:
        import anthropic

        cliente = anthropic.Anthropic(api_key=credenciales.secreto.revelar(), timeout=30.0, max_retries=1)
        try:
            ids = [m.id for m in cliente.models.list()]
        except Exception as exc:  # noqa: BLE001
            raise traducir_error(exc) from exc
        return sorted(set(ids), key=lambda n: (n not in self.info.modelos_sugeridos, self.info.modelos_sugeridos.index(n) if n in self.info.modelos_sugeridos else 0, n))
