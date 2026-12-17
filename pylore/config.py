"""Configuración: `.env` (valores por defecto y compatibilidad) + `data/settings.json` (lo que cambia
la interfaz).

Las claves de API nunca se guardan en `settings.json` ni se devuelven a la interfaz
(ver `credenciales.py`).
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from dotenv import dotenv_values

from . import system
from .i18n import N_, tr

log = logging.getLogger(__name__)

NIVELES_RAZONAMIENTO = ("low", "medium", "high", "xhigh")
# Por defecto, el mejor modelo de Gemini con plan gratuito (página oficial de precios, consultada el
# 2026-12-10). Cada modelo tiene su propia cuota diaria: cuando se agota, la traducción sigue con el
# respaldo (otro Flash gratuito) y, al final, con el ligero (Flash-Lite, 500 peticiones al día, medido).
MODELO_POR_DEFECTO = "gemini-3.8-flash"
RESPALDO_POR_DEFECTO = ({"proveedor": "gemini", "modelo": "gemini-3.6-flash", "nivel": "low"},)
_MODELOS_ANTIGUOS = ("gemini-3.5-flash-lite", "gemini-3.5-flash")  # los de antes por defecto (versión 2)
# Traducir no necesita razonar mucho: con «medium», gemini-4-hydrogen gastaba en razonamiento
# el 51 % de los tokens de una traducción (medido). «low» basta para una traducción fiel.
NIVEL_POR_DEFECTO = "low"
PROVEEDORES_VALIDOS = ("gemini", "openai", "anthropic")
AL_AGOTAR_CUOTA = ("esperar", "detener")


@dataclass
class Ajustes:
    """Ajustes editables desde la pantalla de ajustes (con valores por defecto sensatos)."""

    proveedor: str = "gemini"
    modelo: str = MODELO_POR_DEFECTO
    nivel_razonamiento: str = NIVEL_POR_DEFECTO
    # Modelos de respaldo, en orden: si el principal agota su cuota (o su clave falla), la
    # traducción sigue con el siguiente sin perder nada. [{"proveedor", "modelo", "nivel"}]
    respaldo: list[dict] = field(default_factory=lambda: [dict(e) for e in RESPALDO_POR_DEFECTO])
    # Si se agotan todos: "esperar" (pausa y continúa sola cuando se renueve la cuota)
    # o "detener" (marca el trabajo con error; se puede reintentar luego).
    al_agotar_cuota: str = "esperar"
    # Si el modelo principal agota su cuota, seguir automáticamente con el modelo ligero del mismo
    # proveedor (en Gemini, el gratuito) aunque no esté en la lista de respaldo.
    respaldo_ligero: bool = True
    # Peticiones simultáneas a la API (cada petición agrupa varios párrafos).
    concurrencia: int = 4
    # Límite de peticiones por minuto; 0 = sin límite. Si el servicio responde «demasiadas
    # peticiones», el programa lo reduce solo durante esa traducción.
    peticiones_por_minuto: int = 10
    # Extracción automática de terminología de BabelDOC: mejora la coherencia,
    # pero hace más llamadas a la API. Desactivada para no gastar cuota.
    extraer_terminologia: bool = False
    # Segundos máximos esperando la respuesta de una petición antes de reintentarla.
    # La API a veces deja peticiones colgadas; los modelos con mucho razonamiento tardan más.
    espera_maxima_peticion: int = 120
    # Los PDF se traducen por tramos de N páginas: se puede ver el resultado de cada tramo en la
    # vista previa mientras sigue el resto, y una interrupción nunca pierde tramos terminados.
    # 0 = todo el documento de una vez.
    paginas_por_tramo: int = 10
    # Lotes de párrafos de BabelDOC que se juntan en una sola petición a la API (1 = no agrupar).
    # Cada lote suelto viaja con ~900 tokens de instrucciones; juntarlos ahorra peticiones
    # (lo que se agota en los planes gratuitos) y tokens.
    # 12 desde la versión 2 de los ajustes (antes 8): un tercio menos de peticiones al día.
    lotes_por_peticion: int = 12
    # Idioma de la interfaz: "auto" (el del sistema), "es" o "en".
    idioma_interfaz: str = "auto"
    # Al abrir PyLore, preguntar a GitHub si hay una versión nueva (no envía ningún dato personal).
    buscar_actualizaciones: bool = True
    # Versión portable: al abrir, avisar si la instalable o una anterior han dejado datos que traer.
    avisar_migracion: bool = True
    # Fuentes elegidas por el usuario para las familias que no tiene instaladas (se recuerdan para los
    # siguientes PDF): {familia normalizada: «sistema:<clave>» | «archivo:<nombre en data/fonts>»}.
    fuentes_elegidas: dict[str, str] = field(default_factory=dict)
    # Versión del formato de los ajustes guardados (para actualizar valores por defecto antiguos).
    version: int = 3

    def cadena(self, ligero: str = "") -> list[dict]:
        """Modelo principal seguido de los de respaldo (sin duplicados) y, si `respaldo_ligero` está
        activado y se indica `ligero`, el modelo ligero del proveedor principal al final."""
        vistos: set[tuple[str, str]] = set()
        salida = []
        extra = [{"proveedor": self.proveedor, "modelo": ligero}] if ligero and self.respaldo_ligero else []
        for e in [{"proveedor": self.proveedor, "modelo": self.modelo, "nivel": self.nivel_razonamiento}, *self.respaldo, *extra]:
            clave = (e.get("proveedor", ""), e.get("modelo", ""))
            if clave in vistos or not all(clave):
                continue
            vistos.add(clave)
            salida.append({"proveedor": clave[0], "modelo": clave[1], "nivel": e.get("nivel") or NIVEL_POR_DEFECTO})
        return salida

    def validar(self) -> None:
        if self.proveedor not in PROVEEDORES_VALIDOS:
            raise ValueError(tr("Proveedor no válido: «{p}».", p=self.proveedor))
        if self.nivel_razonamiento not in NIVELES_RAZONAMIENTO:
            raise ValueError(tr("Nivel de razonamiento no válido: «{n}». Usa uno de: {lista}.",
                                n=self.nivel_razonamiento, lista=", ".join(NIVELES_RAZONAMIENTO)))
        if not self.modelo.strip():
            raise ValueError(N_("El nombre del modelo no puede estar vacío."))
        if not isinstance(self.respaldo, list) or len(self.respaldo) > 10:
            raise ValueError(N_("La lista de modelos de respaldo no es válida (máximo 10)."))
        for e in self.respaldo:
            if not isinstance(e, dict) or e.get("proveedor") not in PROVEEDORES_VALIDOS or not str(e.get("modelo", "")).strip():
                raise ValueError(N_("Cada modelo de respaldo necesita proveedor y modelo."))
            if e.get("nivel", NIVEL_POR_DEFECTO) not in NIVELES_RAZONAMIENTO:
                raise ValueError(tr("Nivel de razonamiento no válido en el respaldo: «{n}».", n=e.get("nivel")))
        if self.al_agotar_cuota not in AL_AGOTAR_CUOTA:
            raise ValueError(N_("Opción no válida para cuando se agote la cuota."))
        if not 1 <= int(self.concurrencia) <= 32:
            raise ValueError(N_("La concurrencia debe estar entre 1 y 32."))
        if not 0 <= int(self.peticiones_por_minuto) <= 1000:
            raise ValueError(N_("Las peticiones por minuto deben estar entre 0 y 1000."))
        if not 30 <= int(self.espera_maxima_peticion) <= 900:
            raise ValueError(N_("La espera máxima por petición debe estar entre 30 y 900 segundos."))
        if not 0 <= int(self.paginas_por_tramo) <= 500:
            raise ValueError(N_("Las páginas por tramo deben estar entre 0 y 500."))
        if not 1 <= int(self.lotes_por_peticion) <= 16:
            raise ValueError(N_("Los lotes por petición deben estar entre 1 y 16."))
        if not isinstance(self.fuentes_elegidas, dict) or fuentes_validas(self.fuentes_elegidas) != self.fuentes_elegidas:
            raise ValueError(N_("La lista de fuentes elegidas no es válida."))
        if self.idioma_interfaz not in ("auto", "es", "en"):
            raise ValueError(N_("Idioma de la interfaz no válido."))


def _leer_env(ruta_env: Path) -> dict[str, str]:
    if not ruta_env.is_file():
        return {}
    # dotenv_values tolera finales de línea de Windows (CRLF) y no toca os.environ.
    return {k: (v or "").strip() for k, v in dotenv_values(ruta_env).items()}


def valores_env(carpeta: Path | None = None) -> dict[str, str]:
    """Variables de `.env` (de la app y del usuario) con prioridad para las del sistema."""
    base = _leer_env((carpeta or system.carpeta_app()) / system.NOMBRE_ENV)
    if carpeta is None and system.carpeta_usuario() != system.carpeta_app():
        base.update(_leer_env(system.carpeta_usuario() / system.NOMBRE_ENV))
    claves = ["GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_THINKING_LEVEL", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"]
    for clave in list(base) + claves:
        if os.environ.get(clave, "").strip():
            base[clave] = os.environ[clave].strip()
    return base


_RE_FAMILIA = re.compile(r"[a-z0-9]{1,80}")
_RE_FUENTE_ELEGIDA = re.compile(r"sistema:[a-z0-9]{1,80}|archivo:[\w .()+-]{1,120}\.(?:ttf|otf)", re.IGNORECASE)


def fuentes_validas(datos: object) -> dict[str, str]:
    """Las fuentes elegidas bien formadas ({familia: «sistema:<clave>» | «archivo:<nombre>.ttf»}); lo
    demás se descarta (un ajuste roto no debe borrar los otros)."""
    if not isinstance(datos, dict):
        return {}
    return {k: v for k, v in datos.items() if isinstance(k, str) and isinstance(v, str)
            and _RE_FAMILIA.fullmatch(k) and _RE_FUENTE_ELEGIDA.fullmatch(v)}


def ruta_ajustes() -> Path:
    return system.carpeta_datos() / "settings.json"


def cargar_ajustes(carpeta: Path | None = None) -> Ajustes:
    env = valores_env(carpeta)
    ajustes = Ajustes()
    if env.get("GEMINI_MODEL"):
        ajustes.modelo = env["GEMINI_MODEL"]
    if env.get("GEMINI_THINKING_LEVEL"):
        ajustes.nivel_razonamiento = env["GEMINI_THINKING_LEVEL"].lower()

    archivo = ruta_ajustes() if carpeta is None else carpeta / "data" / "settings.json"
    if archivo.is_file():
        try:
            guardados = json.loads(archivo.read_text(encoding="utf-8"))
            if int(guardados.get("version", 1)) < 2:
                # Versión 1: 8 lotes por petición era el valor por defecto; si no se cambió, pasa a 12.
                if guardados.get("lotes_por_peticion") == 8:
                    guardados["lotes_por_peticion"] = 12
                guardados["version"] = 2
            if int(guardados.get("version", 1)) < 3:
                # Versión 2: Flash-Lite (o 3.5 Flash) por defecto. Pasa al mejor Flash gratuito con otro de
                # respaldo; Flash-Lite sigue al final de la cadena como modelo ligero.
                if guardados.get("proveedor", "gemini") == "gemini" and guardados.get("modelo", MODELO_POR_DEFECTO) in _MODELOS_ANTIGUOS:
                    guardados["modelo"] = MODELO_POR_DEFECTO
                    respaldo = [e for e in guardados.get("respaldo") or [] if isinstance(e, dict)
                                and not (e.get("proveedor") == "gemini" and e.get("modelo") in (*_MODELOS_ANTIGUOS, MODELO_POR_DEFECTO))]
                    guardados["respaldo"] = respaldo or [dict(e) for e in RESPALDO_POR_DEFECTO]
                guardados["version"] = 3
            nombres = {f.name for f in fields(Ajustes)}
            for clave, valor in guardados.items():
                if clave in nombres:
                    setattr(ajustes, clave, valor)
            ajustes.fuentes_elegidas = fuentes_validas(ajustes.fuentes_elegidas)
        except (OSError, ValueError) as exc:
            log.warning("No se pudo leer %s (%s); se usan los valores por defecto.", archivo, exc)

    try:
        ajustes.validar()
    except (ValueError, TypeError) as exc:
        log.warning("Ajustes no válidos (%s); se restauran los valores por defecto.", exc)
        ajustes = Ajustes()
    return ajustes


def guardar_ajustes(ajustes: Ajustes) -> None:
    ajustes.validar()
    destino = ruta_ajustes()
    temporal = destino.with_suffix(".tmp")
    temporal.write_text(json.dumps(asdict(ajustes), indent=2, ensure_ascii=False), encoding="utf-8")
    temporal.replace(destino)
