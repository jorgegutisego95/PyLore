"""Registro de proveedores disponibles (Gemini, OpenAI y Claude, con API key).

Para añadir uno crea un módulo con una subclase de `Proveedor` y añádelo a `_FABRICAS`.
Ver `docs/PROVEEDORES.md`.
"""

from __future__ import annotations

from collections.abc import Callable

from .anthropic_api import ProveedorAnthropic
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
    Proveedor,
    RespuestaLLM,
)
from .gemini import ProveedorGeminiApiKey
from .openai_api import ProveedorOpenAI

_FABRICAS: dict[str, Callable[[], Proveedor]] = {
    "gemini": ProveedorGeminiApiKey,
    "openai": ProveedorOpenAI,
    "anthropic": ProveedorAnthropic,
}


def proveedores_disponibles() -> list[str]:
    return list(_FABRICAS)


def obtener_proveedor(identificador: str) -> Proveedor:
    try:
        return _FABRICAS[identificador]()
    except KeyError as exc:
        raise ValueError(f"Proveedor desconocido: {identificador}") from exc


def crear_cliente(identificador: str, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120) -> ClienteLLM:
    proveedor = obtener_proveedor(identificador)
    credenciales = proveedor.obtener_credenciales()
    if credenciales is None:
        raise ErrorCredenciales("Sin credenciales")
    return proveedor.crear_cliente(credenciales, modelo, nivel_razonamiento, timeout_s)


_LIGEROS: dict[str, str] = {}


def modelo_ligero(identificador: str) -> str:
    """Modelo ligero del proveedor, elegido de su lista real de modelos (se consulta una vez por
    sesión); si la lista no se puede consultar, la reserva conocida ("" si no hay)."""
    if identificador not in _LIGEROS:
        proveedor = obtener_proveedor(identificador)
        try:
            modelos = listar_modelos(identificador)
        except Exception:  # noqa: BLE001 - sin red o sin clave: la reserva conocida
            modelos = []
        _LIGEROS[identificador] = proveedor.elegir_ligero(modelos)
    return _LIGEROS[identificador]


def listar_modelos(identificador: str) -> list[str]:
    proveedor = obtener_proveedor(identificador)
    credenciales = proveedor.obtener_credenciales()
    if credenciales is None:
        raise ErrorCredenciales("Sin credenciales")
    return proveedor.listar_modelos(credenciales)


__all__ = [
    "ClienteLLM",
    "Credenciales",
    "ErrorContenidoBloqueado",
    "ErrorCredenciales",
    "ErrorCuotaAgotada",
    "ErrorLimiteTemporal",
    "ErrorPeticion",
    "ErrorProveedor",
    "ErrorRespuestaIncompleta",
    "ErrorServicio",
    "Proveedor",
    "RespuestaLLM",
    "crear_cliente",
    "listar_modelos",
    "modelo_ligero",
    "obtener_proveedor",
    "proveedores_disponibles",
]
