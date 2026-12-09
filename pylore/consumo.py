"""Consumo real de la API: peticiones y tokens por día y por modelo (datos/consumo.json).

Lo registra el traductor en cada petición (las correctas y las fallidas, porque algunos errores
también cuentan para la cuota) y lo muestran Ajustes y el aviso de cuota agotada. Las cuotas
diarias de Gemini se renuevan a medianoche, hora del Pacífico: el día se cuenta en esa zona.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import rutas

log = logging.getLogger("pylore.consumo")

CAMPOS = ("peticiones", "correctas", "errores", "tokens_entrada", "tokens_razonamiento", "tokens_salida")
DIAS_GUARDADOS = 31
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
    return (carpeta or rutas.carpeta_datos()) / "consumo.json"


def _leer(ruta: Path) -> dict:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def registrar(proveedor: str, modelo: str, correcta: bool, tokens_entrada: int = 0, tokens_razonamiento: int = 0,
              tokens_salida: int = 0, carpeta: Path | None = None) -> None:
    """Suma una petición al día de hoy. Nunca lanza: el consumo es informativo."""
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
            for viejo in sorted(datos)[:-DIAS_GUARDADOS]:
                del datos[viejo]
            temporal = ruta.with_suffix(".tmp")
            temporal.write_text(json.dumps(datos, indent=1), encoding="utf-8")
            temporal.replace(ruta)
    except Exception:  # noqa: BLE001
        log.exception("No se pudo registrar el consumo")


def de_hoy(carpeta: Path | None = None) -> dict[str, dict]:
    """{"gemini:gemini-3.5-flash-lite": {"peticiones": …, …}, …} del día de cuota actual."""
    with _lock:
        return _leer(_ruta(carpeta)).get(dia_de_cuota(), {})


def resumen(carpeta: Path | None = None) -> dict:
    """Para la interfaz: el consumo de hoy por modelo y cuándo se renuevan las cuotas."""
    return {"dia": dia_de_cuota(), "modelos": de_hoy(carpeta), "renovacion_en": segundos_hasta_renovacion()}
