"""Consumo real de la API: peticiones y tokens por día y por modelo (data/usage.json).

Lo registra el traductor en cada petición (las correctas y las fallidas, porque algunos errores
también cuentan para la cuota) y lo muestran Ajustes y el aviso de cuota agotada. Las cuotas
diarias de Gemini se renuevan a medianoche, hora del Pacífico: el día se cuenta en esa zona.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import system

log = logging.getLogger(__name__)

CAMPOS = ("peticiones", "correctas", "errores", "tokens_entrada", "tokens_razonamiento", "tokens_salida")
DIAS_GUARDADOS = 31
LIMITES = "_limites"  # límite diario aprendido de cada modelo: {"gemini:modelo": 500}
_lock = threading.Lock()


def _ahora_pacifico() -> datetime:
    """Hora del Pacífico (zona America/Los_Angeles). Si el sistema no tiene la base de datos de zonas
    horarias (Windows sin el paquete tzdata), una aproximación: UTC-7 de marzo a octubre, UTC-8 el resto."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("America/Los_Angeles")).replace(tzinfo=None)
    except Exception:  # noqa: BLE001
        utc = datetime.now(UTC).replace(tzinfo=None)
        return utc - timedelta(hours=7 if 3 <= utc.month <= 10 else 8)


def dia_de_cuota() -> str:
    return _ahora_pacifico().strftime("%Y-%m-%d")


def segundos_hasta_renovacion() -> int:
    """Segundos hasta la medianoche del Pacífico (cuando Gemini renueva las cuotas diarias)."""
    ahora = _ahora_pacifico()
    manana = (ahora + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((manana - ahora).total_seconds()) + 60


def _ruta(carpeta: Path | None = None) -> Path:
    return (carpeta or system.carpeta_datos()) / "usage.json"


def _leer(ruta: Path) -> dict:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def registrar(proveedor: str, modelo: str, correcta: bool, tokens_entrada: int = 0, tokens_razonamiento: int = 0,
              tokens_salida: int = 0, carpeta: Path | None = None, tipo_error: str = "") -> None:
    """Suma una petición al día de hoy. Nunca lanza: el consumo es informativo. `tipo_error` (si
    falló): «saturado», «limite», «cuota»… para explicar en la interfaz por qué fallaron."""
    try:
        ruta = _ruta(carpeta)
        with _lock:
            datos = _leer(ruta)
            dia = datos.setdefault(dia_de_cuota(), {})
            m = dia.setdefault(f"{proveedor}:{modelo}", dict.fromkeys(CAMPOS, 0))
            m["peticiones"] += 1
            m["correctas" if correcta else "errores"] += 1
            m["tokens_entrada"] += tokens_entrada
            m["tokens_razonamiento"] += tokens_razonamiento
            m["tokens_salida"] += tokens_salida
            if not correcta:
                tipos = m.setdefault("tipos_error", {})
                tipos[tipo_error or "otro"] = tipos.get(tipo_error or "otro", 0) + 1
            for viejo in _dias(datos)[:-DIAS_GUARDADOS]:
                del datos[viejo]
            _escribir(ruta, datos)
    except Exception:  # noqa: BLE001
        log.exception("No se pudo registrar el consumo")


def _dias(datos: dict) -> list[str]:
    return sorted(k for k in datos if k[:1].isdigit())


def _escribir(ruta: Path, datos: dict) -> None:
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(datos, indent=1), encoding="utf-8")
    temporal.replace(ruta)


def guardar_limite(proveedor: str, modelo: str, limite: int | None = None, carpeta: Path | None = None) -> None:
    """Aprende el límite diario de un modelo al agotarse su cuota: el que dice el servicio en su
    mensaje o, si no lo dice, las peticiones gastadas hoy. Sirve para prever cuánto durará un manual."""
    try:
        ruta = _ruta(carpeta)
        clave = f"{proveedor}:{modelo}"
        with _lock:
            datos = _leer(ruta)
            if not limite:
                limite = datos.get(dia_de_cuota(), {}).get(clave, {}).get("peticiones", 0)
            if not limite or limite <= 0:
                return
            datos.setdefault(LIMITES, {})[clave] = int(limite)
            _escribir(ruta, datos)
        log.info("Límite diario aprendido para %s: %d peticiones.", clave, limite)
    except Exception:  # noqa: BLE001
        log.exception("No se pudo guardar el límite diario")


def limites(carpeta: Path | None = None) -> dict[str, int]:
    with _lock:
        return dict(_leer(_ruta(carpeta)).get(LIMITES, {}))


def prevision(proveedor: str, modelo: str, necesarias: int, carpeta: Path | None = None) -> dict | None:
    """¿Cabe hoy? Con el límite aprendido del modelo: cuántas peticiones quedan hoy y cuántos días
    hará falta (0 = termina hoy). Si aún no se conoce el límite de ese modelo (no se ha agotado nunca
    y el servicio no lo publica), solo las peticiones de hoy, sin suponer ningún límite."""
    clave = f"{proveedor}:{modelo}"
    limite = limites(carpeta).get(clave)
    if necesarias <= 0:
        return None
    usadas = de_hoy(carpeta).get(clave, {}).get("peticiones", 0)
    if not limite:
        return {"modelo": modelo, "limite": None, "usadas": usadas, "quedan": None, "dias": None}
    quedan = max(0, limite - usadas)
    dias = 0 if necesarias <= quedan else 1 + math.ceil((necesarias - quedan) / limite)
    return {"modelo": modelo, "limite": limite, "usadas": usadas, "quedan": quedan, "dias": dias}


def de_hoy(carpeta: Path | None = None) -> dict[str, dict]:
    """{"gemini:gemini-3.5-flash-lite": {"peticiones": …, …}, …} del día de cuota actual."""
    with _lock:
        return _leer(_ruta(carpeta)).get(dia_de_cuota(), {})


def resumen(carpeta: Path | None = None) -> dict:
    """Para la interfaz: el consumo de hoy por modelo y cuándo se renuevan las cuotas."""
    return {"dia": dia_de_cuota(), "modelos": de_hoy(carpeta), "renovacion_en": segundos_hasta_renovacion(),
            "limites": limites(carpeta), "historico": historico(carpeta)}


def historico(carpeta: Path | None = None) -> list[dict]:
    """Peticiones y tokens de cada uno de los últimos días guardados (para la gráfica de Ajustes)."""
    with _lock:
        datos = _leer(_ruta(carpeta))
    salida = []
    for dia in _dias(datos):
        modelos = datos[dia].values()
        salida.append({"dia": dia, "peticiones": sum(m.get("peticiones", 0) for m in modelos),
                       "errores": sum(m.get("errores", 0) for m in modelos),
                       "tokens": sum(m.get("tokens_entrada", 0) + m.get("tokens_salida", 0) + m.get("tokens_razonamiento", 0)
                                     for m in modelos)})
    return salida
