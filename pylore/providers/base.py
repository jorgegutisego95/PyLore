"""Interfaz común de proveedores de modelos de lenguaje.

Añadir un proveedor (o un flujo de inicio de sesión) = añadir un módulo que implemente
`Proveedor` y registrarlo en `providers/__init__.py`. El resto de la app solo usa
`ClienteLLM.generar()` y las excepciones de este módulo.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from enum import Enum

from ..i18n import N_


class TipoCredencial(str, Enum):  # noqa: UP042 - igual que jobs.Estado
    API_KEY = "api_key"
    OAUTH = "oauth"  # reservado para inicios de sesión futuros


class Secreto:
    """Envuelve un valor sensible para que no aparezca en `repr`, logs ni JSON por accidente."""

    __slots__ = ("_valor",)

    def __init__(self, valor: str) -> None:
        self._valor = valor

    def revelar(self) -> str:
        return self._valor

    def __bool__(self) -> bool:
        return bool(self._valor)

    def __repr__(self) -> str:
        return "Secreto(«oculto»)"

    __str__ = __repr__


@dataclass
class Credenciales:
    proveedor: str
    tipo: TipoCredencial
    secreto: Secreto
    origen: str = ""  # p. ej. «archivo .env»; nunca el valor
    caduca_en: float | None = None  # para tokens OAuth en el futuro


@dataclass
class RespuestaLLM:
    texto: str
    tokens_entrada: int = 0
    tokens_razonamiento: int = 0
    tokens_salida: int = 0
    tokens_cache: int = 0


# --- Errores normalizados (independientes del proveedor) ---------------------------------

TIPOS_DE_ERROR = ("saturado", "limite", "cuota", "clave", "rechazo", "incompleta", "bloqueo", "red", "otro")


def tipo_de_error(exc: BaseException) -> str:
    """Categoría corta para el desglose del consumo («¿por qué fallaron las peticiones?»)."""
    nombre = type(exc).__name__
    texto = str(exc)
    if nombre == "ErrorServicio":
        if any(m in texto for m in ("503", "UNAVAILABLE", "overloaded", "high demand", "529")):
            return "saturado"
        return "red"
    return {
        "ErrorLimiteTemporal": "limite", "ErrorCuotaAgotada": "cuota", "ErrorCredenciales": "clave",
        "ErrorPeticion": "rechazo", "ErrorRespuestaIncompleta": "incompleta", "ErrorContenidoBloqueado": "bloqueo",
    }.get(nombre, "otro")



def motivo_legible(exc: BaseException) -> str:
    """Por qué un modelo deja de estar disponible, en palabras (sin nombres de clases de Python).
    Devuelve el texto en español marcado para el catálogo; quien lo muestra lo pasa por tr()."""
    nombre = type(exc).__name__
    if nombre == "ErrorCuotaAgotada":
        return N_("no está incluido en tu plan") if getattr(exc, "permanente", False) else N_("ha agotado su límite diario de peticiones")
    return {
        "ErrorCredenciales": N_("su clave no es válida o falta"),
        "ErrorPeticion": N_("ha rechazado la petición (modelo o ajustes no admitidos)"),
        "ErrorLimiteTemporal": N_("está limitando las peticiones"),
        "ErrorServicio": N_("no responde o está saturado"),
        "ErrorSaturacion": N_("no ha respondido tras varios intentos seguidos"),
        "ErrorRespuestaIncompleta": N_("ha devuelto respuestas incompletas"),
        "ErrorContenidoBloqueado": N_("ha bloqueado el contenido con sus filtros"),
    }.get(nombre, N_("ha fallado"))


class ErrorProveedor(Exception):
    """Error base. `mensaje_usuario` es apto para la interfaz (en español, sin detalles técnicos)."""

    mensaje_usuario = N_("Ha fallado la conexión con el servicio de traducción.")
    reintentable = False
    # Para el siguiente modelo de la cadena de respaldo: ¿merece la pena probar otro modelo?
    cambiar_de_modelo = False

    def __init__(self, detalle: str = "", mensaje_usuario: str | None = None, espera_sugerida: float | None = None) -> None:
        super().__init__(detalle or self.mensaje_usuario)
        if mensaje_usuario:
            self.mensaje_usuario = mensaje_usuario
        self.espera_sugerida = espera_sugerida


class ErrorCredenciales(ErrorProveedor):
    cambiar_de_modelo = True
    mensaje_usuario = N_("La clave de la API no es válida o falta. Revísala en Ajustes → Proveedores de IA.")


class ErrorCuotaAgotada(ErrorProveedor):
    """Cuota diaria (o de facturación) agotada: no tiene sentido reintentar ahora."""

    cambiar_de_modelo = True
    # True si el modelo no tiene cuota en el plan (esperar no sirve de nada).
    permanente = False
    mensaje_usuario = (
        N_("Se ha agotado la cuota diaria de la API para este modelo. Lo ya traducido queda guardado "
        "en caché: vuelve a intentarlo cuando se renueve la cuota o elige otro modelo en Ajustes.")
    )


class ErrorLimiteTemporal(ErrorProveedor):
    """Límite por minuto o saturación momentánea: se reintenta con espera."""

    reintentable = True
    mensaje_usuario = N_("El servicio está limitando las peticiones; reintentando…")

    def __init__(self, detalle: str = "", espera_sugerida: float | None = None) -> None:
        super().__init__(detalle, espera_sugerida=espera_sugerida)


class ErrorServicio(ErrorProveedor):
    """Errores 5xx o de red: se reintenta con espera."""

    reintentable = True
    mensaje_usuario = N_("El servicio de traducción no responde; reintentando…")


class ErrorPeticion(ErrorProveedor):
    """Petición rechazada (400): modelo inexistente, parámetro no admitido…"""

    cambiar_de_modelo = True

    mensaje_usuario = N_("El servicio ha rechazado la petición. Revisa el modelo y el nivel de razonamiento en Ajustes.")


class ErrorRespuestaIncompleta(ErrorProveedor):
    mensaje_usuario = N_("El modelo devolvió una respuesta incompleta (se cortó por longitud).")


class ErrorContenidoBloqueado(ErrorProveedor):
    mensaje_usuario = N_("El servicio ha bloqueado un fragmento por sus filtros de contenido.")


# --- Interfaces --------------------------------------------------------------------------


class ClienteLLM(abc.ABC):
    """Cliente ya autenticado y configurado (modelo, razonamiento…)."""

    modelo: str

    @abc.abstractmethod
    def generar(self, prompt: str, sistema: str | None = None, formato_json: bool = False) -> RespuestaLLM:
        """Envía un prompt y devuelve el texto. Lanza subclases de `ErrorProveedor`."""

    def parametros_cache(self) -> dict[str, str]:
        """Parámetros que cambian el resultado (invalidan la caché de traducciones)."""
        return {"modelo": self.modelo}


@dataclass
class InfoProveedor:
    id: str
    nombre: str
    tipos_credencial: tuple[TipoCredencial, ...]
    modelos_sugeridos: tuple[str, ...] = ()
    niveles_razonamiento: tuple[str, ...] = ()
    modelo_recomendado: str = ""
    url_claves: str = ""  # página oficial donde el usuario crea su clave
    pista_clave: str = ""  # cómo empieza una clave válida (solo orientativo)
    ayuda: str = ""
    extra: dict = field(default_factory=dict)
    # Modelo ligero: el más barato/rápido, el que se usa por defecto y como respaldo automático.
    # `patrones_ligero`: trozos de nombre que lo identifican en la lista real de modelos, por
    # preferencia; `modelo_ligero`: reserva conocida si no se puede consultar la lista.
    patrones_ligero: tuple[str, ...] = ()
    modelo_ligero: str = ""
    plan_gratuito: bool = False  # ¿tiene la API un plan gratuito? (hoy solo Gemini)


class Proveedor(abc.ABC):
    """Proveedor con API key guardada en el llavero del sistema (o en .env)."""

    info: InfoProveedor

    def obtener_credenciales(self) -> Credenciales | None:
        from .. import credentials

        valor, origen = credentials.leer(self.info.id)
        if not valor:
            return None
        return Credenciales(self.info.id, TipoCredencial.API_KEY, Secreto(valor), origen=origen)

    @abc.abstractmethod
    def crear_cliente(
        self, credenciales: Credenciales, modelo: str, nivel_razonamiento: str | None, timeout_s: int = 120
    ) -> ClienteLLM:
        ...

    @abc.abstractmethod
    def listar_modelos(self, credenciales: Credenciales) -> list[str]:
        """Modelos de texto disponibles para esa clave (consultados a la API del proveedor)."""

    def elegir_ligero(self, modelos: list[str]) -> str:
        """El modelo ligero de una lista real: el primer patrón que encaje y, dentro de él, la versión
        más alta (gemini-3.5-flash-lite antes que gemini-2.5-flash-lite). Si nada encaja, la reserva."""
        import re

        def version(nombre: str) -> tuple:
            return tuple(int(n) for n in re.findall(r"\d+", nombre))

        for patron in self.info.patrones_ligero:
            candidatos = [m for m in modelos if patron in m.lower() and "preview" not in m.lower()]
            if candidatos:
                return max(candidatos, key=lambda m: (version(m), -len(m)))
        return self.info.modelo_ligero

    def recomendar(self, modelos: list[str]) -> str:
        """Modelo que se propone al configurar. Con plan gratuito, el mejor modelo gratuito si está en la
        lista (en Gemini, «gemini-3.8-flash»); si no, o en los proveedores de pago, el ligero."""
        if self.info.plan_gratuito and self.info.modelo_recomendado in modelos:
            return self.info.modelo_recomendado
        return self.elegir_ligero(modelos) or self.info.modelo_recomendado

    def nivel_admitido(self, nivel: str | None) -> str | None:
        """Ajusta el nivel de razonamiento a los que admite el proveedor."""
        niveles = self.info.niveles_razonamiento
        if not nivel or not niveles:
            return nivel
        if nivel in niveles:
            return nivel
        orden = ("low", "medium", "high", "xhigh", "max")
        mejor = [n for n in niveles if orden.index(n) <= orden.index(nivel)] if nivel in orden else []
        return mejor[-1] if mejor else niveles[0]

    def estado(self) -> dict:
        """Resumen apto para la interfaz (nunca incluye la clave)."""
        from .. import credentials

        e = credentials.estado(self.info.id)
        return {
            "proveedor": self.info.id,
            "nombre": self.info.nombre,
            "configurado": e.configurada,
            "origen": e.origen,
            "url_claves": self.info.url_claves,
            "pista_clave": self.info.pista_clave,
            "modelos_sugeridos": list(self.info.modelos_sugeridos),
            "modelo_recomendado": self.info.modelo_recomendado,
            "modelo_ligero": self.info.modelo_ligero,
            "plan_gratuito": self.info.plan_gratuito,
            "niveles": list(self.info.niveles_razonamiento),
            "ayuda": self.info.ayuda,
        }
