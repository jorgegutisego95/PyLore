"""Almacén de claves de API.

Orden de búsqueda de la clave de un proveedor:
1. Llavero del sistema (Windows: Administrador de credenciales; Linux: GNOME Keyring/KWallet
   vía Secret Service; macOS: Llavero). Es donde se guardan las claves que se pegan en la interfaz.
2. Variable de entorno o archivo `.env` (compatibilidad con la versión anterior y con la CLI).
3. Si el sistema no tiene llavero, archivo `datos/credenciales.json` con permisos solo para el
   usuario (se avisa en la interfaz de que es menos seguro).

Las claves nunca se devuelven a la interfaz (ni siquiera un fragmento): solo «hay clave» y su origen.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from . import registro, rutas
from .textos import N_

log = logging.getLogger("pylore.credenciales")

SERVICIO = "pylore"
VARIABLES_ENTORNO = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
VALORES_EJEMPLO = {"", "TU_API_KEY_DE_GEMINI", "TU_CLAVE_API_DE_GEMINI_AQUI", "TU_API_KEY"}

_lock = threading.Lock()


@dataclass
class EstadoClave:
    configurada: bool
    origen: str = ""  # «llavero del sistema», «archivo .env», «archivo local»


def _llavero():
    try:
        import keyring
        from keyring.backends import fail

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring):
            return None
        return keyring
    except Exception:  # noqa: BLE001
        return None


def hay_llavero() -> bool:
    return _llavero() is not None


def _ruta_fichero() -> Path:
    return rutas.carpeta_datos() / "credenciales.json"


def _leer_fichero() -> dict[str, str]:
    ruta = _ruta_fichero()
    if not ruta.is_file():
        return {}
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _escribir_fichero(datos: dict[str, str]) -> None:
    ruta = _ruta_fichero()
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(ruta)


def _de_entorno(proveedor: str) -> str | None:
    from . import config

    var = VARIABLES_ENTORNO.get(proveedor)
    if not var:
        return None
    valor = config.valores_env().get(var, "").strip()
    return None if valor in VALORES_EJEMPLO else valor


def leer(proveedor: str) -> tuple[str | None, str]:
    """Devuelve (clave, origen) o (None, "")."""
    with _lock:
        k = _llavero()
        if k is not None:
            try:
                valor = k.get_password(SERVICIO, proveedor)
                if valor:
                    registro.registrar_secreto(valor)
                    return valor, N_("llavero del sistema")
            except Exception as exc:  # noqa: BLE001
                log.warning("No se pudo leer el llavero del sistema: %s", type(exc).__name__)
        valor = _leer_fichero().get(proveedor)
        if valor:
            registro.registrar_secreto(valor)
            return valor, N_("archivo local")
    valor = _de_entorno(proveedor)
    if valor:
        registro.registrar_secreto(valor)
        return valor, N_("archivo .env")
    return None, ""


def guardar(proveedor: str, clave: str) -> str:
    """Guarda la clave y devuelve dónde se ha guardado."""
    clave = clave.strip()
    if not clave:
        raise ValueError(N_("La clave está vacía."))
    registro.registrar_secreto(clave)
    with _lock:
        k = _llavero()
        if k is not None:
            try:
                k.set_password(SERVICIO, proveedor, clave)
                datos = _leer_fichero()
                if datos.pop(proveedor, None) is not None:
                    _escribir_fichero(datos)
                return N_("llavero del sistema")
            except Exception as exc:  # noqa: BLE001
                log.warning("No se pudo guardar en el llavero (%s); se usa archivo local.", type(exc).__name__)
        datos = _leer_fichero()
        datos[proveedor] = clave
        _escribir_fichero(datos)
        return N_("archivo local")


def borrar(proveedor: str) -> None:
    with _lock:
        k = _llavero()
        if k is not None:
            try:
                k.delete_password(SERVICIO, proveedor)
            except Exception:  # noqa: BLE001 - no existía
                pass
        datos = _leer_fichero()
        if datos.pop(proveedor, None) is not None:
            _escribir_fichero(datos)


def estado(proveedor: str) -> EstadoClave:
    valor, origen = leer(proveedor)
    if not valor:
        return EstadoClave(False)
    return EstadoClave(True, origen)
