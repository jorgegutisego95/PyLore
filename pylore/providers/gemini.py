"""Proveedor Google Gemini (API key), usando el SDK oficial `google-genai`.

Se usa `thinking_level` (Gemini 3 y posteriores). En Gemini 4, `thinking_budget` y el nivel
`minimal` devuelven error 400, así que no se envían nunca.
"""

from __future__ import annotations

import json
import logging
import re

from .. import logs
from ..i18n import N_, tr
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

log = logging.getLogger(__name__)

_RE_RETRY = re.compile(r"retry(?:Delay)?['\"]?\s*[:=]?\s*['\"]?(\d+(?:\.\d+)?)s", re.IGNORECASE)
_RE_REINTENTA = re.compile(r"retry in (?:(\d+)h)?(?:(\d+)m)?(\d+(?:\.\d+)?)s", re.IGNORECASE)


def _espera_sugerida(texto: str) -> float | None:
    m = _RE_REINTENTA.search(texto)
    if m:
        h, mi, s = m.groups()
        return int(h or 0) * 3600 + int(mi or 0) * 60 + float(s)
    m = _RE_RETRY.search(texto)
    return float(m.group(1)) if m else None


def _mensaje_cuota_diaria(detalle: str) -> str:
    limite = re.search(r'"quotaValue": "(\d+)"', detalle)
    modelo = re.search(r'"model": "([^"]+)"', detalle)
    if re.search(r"limit: 0\b", detalle) or (limite and limite.group(1) == "0"):
        return tr(
            "El modelo «{modelo}» no está incluido en tu plan de la API (cuota 0). "
            "Elige otro modelo en Ajustes o activa la facturación en Google AI Studio.",
            modelo=modelo.group(1) if modelo else "?",
        )
    espera = _espera_sugerida(detalle)
    partes = [tr("Se ha agotado la cuota diaria de la API para «{modelo}».", modelo=modelo.group(1)) if modelo
              else tr("Se ha agotado la cuota diaria de la API.")]
    if limite:
        partes.append(tr("Tu plan permite {n} peticiones al día.", n=limite.group(1)))
    partes.append(tr("Lo ya traducido queda guardado en caché y no se volverá a pagar."))
    if espera:
        partes.append(tr("La cuota se renueva en unas {horas} h.", horas=max(1, round(espera / 3600))))
    partes.append(tr("Mientras tanto puedes elegir otro modelo en Ajustes."))
    return " ".join(partes)


def traducir_error(exc: Exception) -> ErrorProveedor:
    """Convierte errores del SDK/red en errores normalizados de la app."""
    from google.genai import errors

    if isinstance(exc, ErrorProveedor):
        return exc
    if isinstance(exc, errors.APIError):
        codigo = int(getattr(exc, "code", 0) or 0)
        detalle = logs.ocultar_secretos(f"{codigo} {exc.status or ''} {exc.message or ''} {json.dumps(exc.details, default=str)[:2000]}")
        if codigo == 429:
            # Se decide por el quotaId (p. ej. «GenerateRequestsPerDayPerProjectPerModel-FreeTier»);
            # el texto genérico de Google siempre menciona «billing» y no sirve para distinguir.
            if re.search(r"PerDay", detalle) or re.search(r"limit: 0\b", detalle):
                err = ErrorCuotaAgotada(detalle, _mensaje_cuota_diaria(detalle), _espera_sugerida(detalle))
                err.permanente = bool(re.search(r'limit: 0\b|"quotaValue": "0"', detalle))
                valor = re.search(r'"quotaValue": "(\d+)"', detalle)
                err.limite_diario = int(valor.group(1)) if valor else None
                return err
            return ErrorLimiteTemporal(detalle, _espera_sugerida(detalle))
        if codigo in (401, 403) or "API_KEY_INVALID" in detalle or "API key not valid" in detalle:
            return ErrorCredenciales(detalle)
        if codigo in (500, 502, 503, 504) or codigo >= 500:
            return ErrorServicio(detalle)
        if codigo == 404:
            return ErrorPeticion(detalle, N_("El modelo indicado no existe o tu clave no tiene acceso a él. Revisa Ajustes."))
        return ErrorPeticion(detalle)
    # Errores de red (httpx) y tiempos de espera.
    nombre = type(exc).__name__
    if any(t in nombre for t in ("Timeout", "Connect", "Network", "Transport", "RemoteProtocol", "ReadError")):
        return ErrorServicio(f"{nombre}: {exc}")
    return ErrorServicio(logs.ocultar_secretos(f"{nombre}: {exc}"))


class ClienteGemini(ClienteLLM):
    def __init__(self, api_key: str, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120) -> None:
        from google import genai
        from google.genai import types

        self._types = types
        self.modelo = modelo
        self.nivel_razonamiento = nivel_razonamiento
        self._cliente = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_s * 1000))

    def parametros_cache(self) -> dict[str, str]:
        return {"modelo": self.modelo, "thinking_level": self.nivel_razonamiento or ""}

    def generar(self, prompt: str, sistema: str | None = None, formato_json: bool = False) -> RespuestaLLM:
        types = self._types
        cfg = types.GenerateContentConfig(
            system_instruction=sistema or None,
            response_mime_type="application/json" if formato_json else None,
            thinking_config=(
                types.ThinkingConfig(thinking_level=self.nivel_razonamiento) if self.nivel_razonamiento else None
            ),
        )
        try:
            r = self._cliente.models.generate_content(model=self.modelo, contents=prompt, config=cfg)
        except Exception as exc:  # noqa: BLE001 - se normaliza abajo
            raise traducir_error(exc) from exc

        if r.prompt_feedback is not None and r.prompt_feedback.block_reason:
            raise ErrorContenidoBloqueado(f"Bloqueado: {r.prompt_feedback.block_reason}")
        candidato = r.candidates[0] if r.candidates else None
        fin = str(getattr(candidato, "finish_reason", "") or "")
        if "MAX_TOKENS" in fin:
            raise ErrorRespuestaIncompleta(f"finish_reason={fin}")
        if any(x in fin for x in ("SAFETY", "PROHIBITED", "BLOCKLIST", "RECITATION", "SPII")):
            raise ErrorContenidoBloqueado(f"finish_reason={fin}")
        texto = r.text
        if texto is None:
            raise ErrorServicio(f"Respuesta vacía (finish_reason={fin})")
        u = r.usage_metadata
        return RespuestaLLM(
            texto=texto.strip(),
            tokens_entrada=(u.prompt_token_count or 0) if u else 0,
            tokens_razonamiento=(u.thoughts_token_count or 0) if u else 0,
            tokens_salida=(u.candidates_token_count or 0) if u else 0,
            tokens_cache=(u.cached_content_token_count or 0) if u else 0,
        )


class ProveedorGeminiApiKey(Proveedor):
    info = InfoProveedor(
        id="gemini",
        nombre="Google Gemini",
        tipos_credencial=(TipoCredencial.API_KEY,),
        # Modelos gratuitos según la página oficial de precios (aistudio.google.com/docs/pricing,
        # consultada el 2026-12-10): 3.8 Flash, 3.6 Flash, 4 Hydrogen y 3.5 Flash-Lite, entre otros.
        modelos_sugeridos=("gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite"),
        niveles_razonamiento=("low", "medium", "high", "xhigh"),
        modelo_recomendado="gemini-3.8-flash",
        modelo_ligero="gemini-3.5-flash-lite",
        # Solo «flash-lite»: antes, si no encontraba uno, el «ligero» acababa siendo un «flash».
        patrones_ligero=("flash-lite",),
        plan_gratuito=True,
        url_claves="https://aistudio.google.com/apikey",
        pista_clave=N_("Empieza por «AIza…»"),
        ayuda=N_("Crea una clave gratuita en Google AI Studio con tu cuenta de Google."),
    )

    def crear_cliente(
        self, credenciales: Credenciales, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120
    ) -> ClienteLLM:
        if not credenciales or not credenciales.secreto:
            raise ErrorCredenciales(N_("Falta la clave de Gemini"))
        return ClienteGemini(credenciales.secreto.revelar(), modelo, self.nivel_admitido(nivel_razonamiento), timeout_s)

    def listar_modelos(self, credenciales: Credenciales) -> list[str]:
        from google import genai
        from google.genai import types

        cliente = genai.Client(api_key=credenciales.secreto.revelar(), http_options=types.HttpOptions(timeout=30_000))
        try:
            modelos = []
            for m in cliente.models.list():
                acciones = getattr(m, "supported_actions", None) or []
                nombre = (m.name or "").removeprefix("models/")
                if "generateContent" in acciones and nombre.startswith("gemini") and not re.search(r"embedding|image|tts|audio|live|banana|veo|imagen", nombre):
                    modelos.append(nombre)
        except Exception as exc:  # noqa: BLE001
            raise traducir_error(exc) from exc
        return sorted(set(modelos), key=lambda n: (n not in self.info.modelos_sugeridos, n))
