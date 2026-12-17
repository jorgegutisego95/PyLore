"""Pasar los datos entre las dos versiones de Windows: la portable **migra** (mueve) los de la instalable o
de las anteriores, y la instalable **importa** (copia) los de una carpeta portable. En Linux y macOS no hay
ninguna de las dos cosas.

Esas guardan en la carpeta del usuario (ajustes, claves sin llavero, historial, cola, glosario, trabajos
a medias y registros) y en «Documentos/PyLore» (los PDF arrastrados a la ventana y sus traducciones). La
portable lo guarda todo junto a `PyLore.exe`.

Son datos del usuario, así que se hace en tres pasos: se **copia** todo (si algo falla, se deshace y no
cambia nada), se escriben la cola y el historial unidos y con las rutas nuevas, y solo entonces se
**borran** los originales. Un PDF nunca se pisa (se añade « (2)»). De lo demás manda lo que se trae, y
lo que hubiera en el destino queda al lado con `.antes-de-migrar`. No se tocan `window/` (navegador
interno) ni `data/update/` (restos de actualizaciones): no son datos del usuario.
"""

from __future__ import annotations

import filecmp
import json
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import system
from .i18n import N_
from .jobs import MAX_HISTORIAL

log = logging.getLogger(__name__)

COPIA_PREVIA = ".antes-de-migrar"
_SIN_TOCAR = ({"window"}, {"data", "update"})
_REGISTROS = ("pylore.log", "crash.log", "startup.log")
_UBICACION = "location.txt"  # en `data/` de la portable: dónde estaba la última vez que se abrió


@dataclass
class Resultado:
    movidos: int = 0
    pendientes: int = 0  # copiados, pero el original estaba abierto en otro programa y no se pudo borrar


def disponible() -> bool:
    """Solo la versión portable empaquetada (la que lleva `portable.txt`) trae datos de otra."""
    return (system.es_windows() and system.esta_empaquetado() and system.es_portable()
            and system.carpeta_usuario_instalada().resolve() != system.carpeta_app().resolve())


def puede_importar() -> bool:
    """Solo la versión instalada en Windows (la que tiene desinstalador) importa de una portable."""
    return system.es_windows() and system.esta_empaquetado() and (system.carpeta_app() / "unins000.exe").is_file()


def reubicar() -> None:
    """Si la carpeta portable se ha movido (otra letra de la memoria USB, otra carpeta), la cola y el
    historial pasan a apuntar a donde está ahora. Se llama al abrir, antes de leer la cola."""
    if not disponible():
        return
    datos, programa = system.carpeta_datos(), system.carpeta_app()
    marca = datos / _UBICACION
    try:
        antes = Path(marca.read_text(encoding="utf-8").strip()) if marca.is_file() else None
        if antes == programa:
            return
        if antes is not None and antes.is_absolute():
            carpetas = [(antes / "data", datos), (antes / "manuales", programa / "manuales")]
            for nombre in ("history.json", "queue.json"):
                ruta = datos / nombre
                contenido = _leer_json(ruta, None)
                if contenido is not None and (nuevo := _rutas_nuevas(contenido, {}, carpetas)) != contenido:
                    temporal = ruta.with_suffix(".tmp")
                    temporal.write_text(json.dumps(nuevo, ensure_ascii=False, indent=1), encoding="utf-8")
                    temporal.replace(ruta)
        marca.write_text(str(programa), encoding="utf-8")
    except OSError as exc:
        log.warning("No se pudieron actualizar las rutas tras mover la carpeta portable (%s).", exc)


def _archivos(raiz: Path, excluir: Path) -> list[Path]:
    """Los archivos bajo `raiz` (rutas relativas), sin enlaces y sin entrar en `excluir` (la carpeta del
    programa, si alguien ha descomprimido la portable dentro de «Documentos/PyLore»)."""
    salida, excluir = [], excluir.resolve()
    for carpeta, subcarpetas, archivos in os.walk(raiz):
        aqui = Path(carpeta)
        subcarpetas[:] = [s for s in subcarpetas if (aqui / s).resolve() != excluir]
        salida += [(aqui / a).relative_to(raiz) for a in archivos if not (aqui / a).is_symlink()]
    return sorted(salida)


def _sin_tocar(relativa: Path) -> bool:
    return any(set(relativa.parts[:len(p)]) == p for p in _SIN_TOCAR)


def _del_usuario() -> list[Path]:
    origen = system.carpeta_usuario_instalada()
    if not origen.is_dir() or origen.resolve() == system.carpeta_app().resolve():
        return []
    return [r for r in _archivos(origen, system.carpeta_app()) if not _sin_tocar(r) and r.as_posix() != "data/" + _UBICACION]


def hay_datos() -> bool:
    """¿Hay en la carpeta del usuario algo que traer? Los registros y los restos no cuentan."""
    if not disponible():
        return False
    return any(r.parts[0] in ("data", "datos") or r.name in (system.NOMBRE_GLOSARIO, "glosario.csv", system.NOMBRE_ENV)
               for r in _del_usuario())


# ─── Migrar ───────────────────────────────────────────────────────────────────────────────────
class _Copia:
    """Escrituras en el destino que se pueden deshacer: recuerda lo creado y guarda lo que sustituye."""

    def __init__(self) -> None:
        self.creados: list[Path] = []
        self.previos: list[tuple[Path, Path]] = []  # (destino, su copia)

    def preparar(self, destino: Path) -> None:
        destino.parent.mkdir(parents=True, exist_ok=True)
        if destino.is_file():
            previa = _libre(destino.with_name(destino.name + COPIA_PREVIA))
            shutil.copy2(destino, previa)
            self.previos.append((destino, previa))
        else:
            self.creados.append(destino)

    def copiar(self, origen: Path, destino: Path) -> None:
        self.preparar(destino)
        shutil.copy2(origen, destino)

    def escribir(self, destino: Path, datos) -> None:
        self.preparar(destino)
        temporal = destino.with_name(destino.name + ".tmp")
        temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
        temporal.replace(destino)

    def deshacer(self) -> None:
        for destino in self.creados:
            destino.unlink(missing_ok=True)
        for destino, previa in reversed(self.previos):
            previa.replace(destino)


def _libre(ruta: Path) -> Path:
    """`ruta` o, si ya existe, «nombre (2).ext», «nombre (3).ext»…"""
    libre, n = ruta, 2
    while libre.exists():
        libre = ruta.with_name(f"{ruta.stem} ({n}){ruta.suffix}")
        n += 1
    return libre


def _leer_json(ruta: Path, por_defecto):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return por_defecto


def _rutas_nuevas(valor, archivos: dict[Path, Path], carpetas: list[tuple[Path, Path]]):
    """Cambia en la cola o el historial las rutas que apuntaban a las carpetas de antes."""
    if isinstance(valor, dict):
        return {k: _rutas_nuevas(v, archivos, carpetas) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_rutas_nuevas(v, archivos, carpetas) for v in valor]
    if not isinstance(valor, str) or not valor:
        return valor
    ruta = Path(valor)
    if not ruta.is_absolute():
        return valor
    if ruta in archivos:
        return str(archivos[ruta])
    for vieja, nueva in carpetas:
        if ruta.is_relative_to(vieja):
            return str(nueva / ruta.relative_to(vieja))
    return valor


def _unir(traidos: list, propios: list) -> list:
    """Las dos listas de trabajos sin repetir identificadores (manda lo que se trae)."""
    vistos, salida = set(), []
    for t in [*traidos, *propios]:
        if isinstance(t, dict) and t.get("id") not in vistos:
            vistos.add(t.get("id"))
            salida.append(t)
    return salida


def _cola(datos) -> dict:
    return datos if isinstance(datos, dict) else {"pausada": False, "trabajos": datos or []}


def migrar() -> Resultado:
    """Mueve a la carpeta del programa los datos de la instalable o de versiones anteriores. Quien llama se
    asegura de que no hay nada traduciéndose y vuelve a leer la cola después. Si falla la copia, lanza la
    excepción y todo queda como estaba."""
    usuario, documentos = system.carpeta_usuario_instalada(), system.biblioteca_instalada()
    if usuario.is_dir():
        system.migrar_nombres_antiguos(usuario)
    carpetas = [(documentos, system.carpeta_biblioteca()), (usuario / "data", system.carpeta_datos())]
    resultado = _traer(usuario, _del_usuario(), documentos, carpetas, borrar=True)
    log.info("Datos traídos a la versión portable: %d archivos (%d sin borrar).", resultado.movidos, resultado.pendientes)
    return resultado


def buscar_portable(carpeta: Path) -> Path:
    """La carpeta de una portable a partir de la elegida (ella o la «PyLore» que tenga dentro). ValueError si no
    lo es: hace falta el ejecutable o la marca, algo que traer y que no sea la instalada."""
    for candidata in (carpeta, carpeta / "PyLore"):
        es_pylore = (candidata / "portable.txt").is_file() or (candidata / "PyLore.exe").is_file()
        con_datos = (candidata / "data").is_dir() or (candidata / "manuales").is_dir()
        if es_pylore and con_datos and candidata.resolve() != system.carpeta_app().resolve():
            return candidata.resolve()
    raise ValueError(N_("En esa carpeta no hay una versión portable de PyLore con datos que importar."))


def importar(carpeta: Path) -> Resultado:
    """Copia a la instalada los datos de la portable de `carpeta`, que queda como estaba. Solo se toma lo que
    es del usuario (nunca el programa)."""
    portable = buscar_portable(carpeta)
    datos = portable / "data"
    archivos = [Path("data") / r for r in _archivos(datos, system.carpeta_app())
                if r.parts[0] != "update" and r.as_posix() != _UBICACION] if datos.is_dir() else []
    archivos += [Path(n) for n in (system.NOMBRE_GLOSARIO, system.NOMBRE_ENV, *_REGISTROS) if (portable / n).is_file()]
    marca = datos / _UBICACION
    antes = Path(marca.read_text(encoding="utf-8").strip()) if marca.is_file() else portable
    # Las rutas guardadas pueden ser de donde estaba antes (otra letra de la memoria) o de donde está ahora.
    carpetas = [(raiz / nombre, destino) for raiz in (antes, portable)
                for nombre, destino in (("manuales", system.carpeta_biblioteca()), ("data", system.carpeta_datos()))]
    resultado = _traer(portable, archivos, portable / "manuales", carpetas, borrar=False)
    log.info("Importados %d archivos de la versión portable de %s.", resultado.movidos, portable)
    return resultado


def _traer(usuario: Path, archivos: list[Path], documentos: Path, carpetas: list[tuple[Path, Path]], *,
           borrar: bool) -> Resultado:
    """Copia `archivos` (relativos a `usuario`) y los PDF de `documentos` a las carpetas de esta copia; con
    `borrar`, elimina después los originales."""
    destino, biblioteca = system.carpeta_usuario(), system.carpeta_biblioteca()
    copia, movidos, originales = _Copia(), {}, []
    # Descomprimida en «Documentos», la carpeta del programa *es* la biblioteca antigua: esos PDF ya están
    # aquí, y recorrerla movería el propio programa.
    programa = system.carpeta_app().resolve()
    try:
        if documentos.is_dir() and not documentos.resolve().is_relative_to(programa):
            for r in _archivos(documentos, system.carpeta_app()):
                origen, nuevo = documentos / r, biblioteca / r
                if nuevo.is_file() and not filecmp.cmp(origen, nuevo, shallow=False):
                    nuevo = _libre(nuevo)
                if not nuevo.is_file():
                    copia.copiar(origen, nuevo)
                movidos[origen] = nuevo
                originales.append(origen)

        unidos = {}
        for r in archivos:
            origen, nuevo, nombre = usuario / r, destino / r, r.as_posix()
            originales.append(origen)
            if nombre in ("data/history.json", "data/queue.json", "data/credentials.json"):
                unidos[nombre] = origen
                continue
            if r.name.startswith(_REGISTROS):
                nuevo = _libre(destino / "data" / "logs-anteriores" / r.name)
            elif r.parts[0] == ".cache" and nuevo.is_file():
                continue  # se vuelve a descargar solo: vale la que ya hay
            if not (nuevo.is_file() and filecmp.cmp(origen, nuevo, shallow=False)):
                copia.copiar(origen, nuevo)
            movidos[origen] = nuevo

        if "data/history.json" in unidos:
            traido = _rutas_nuevas(_leer_json(unidos["data/history.json"], []), movidos, carpetas)
            todo = _unir(traido, _leer_json(destino / "data" / "history.json", []))
            todo.sort(key=lambda x: x.get("creado") or 0, reverse=True)
            copia.escribir(destino / "data" / "history.json", todo[:MAX_HISTORIAL])
        if "data/queue.json" in unidos:
            traida = _cola(_rutas_nuevas(_leer_json(unidos["data/queue.json"], []), movidos, carpetas))
            propia = _cola(_leer_json(destino / "data" / "queue.json", []))
            copia.escribir(destino / "data" / "queue.json", {
                "pausada": bool(traida.get("pausada") or propia.get("pausada")),
                "trabajos": _unir(traida.get("trabajos") or [], propia.get("trabajos") or [])})
        if "data/credentials.json" in unidos:  # solo existe en equipos sin llavero
            ruta = destino / "data" / "credentials.json"
            copia.escribir(ruta, _leer_json(ruta, {}) | _leer_json(unidos["data/credentials.json"], {}))
    except BaseException:
        copia.deshacer()
        raise

    # La cola, el historial y las claves se han unido: sus copias previas sobran.
    for escrito, previa in copia.previos:
        if escrito.name in ("history.json", "queue.json", "credentials.json"):
            previa.unlink(missing_ok=True)
    resultado = Resultado(movidos=len(originales))
    if not borrar:
        return resultado
    for origen in originales:
        try:
            origen.unlink()
        except OSError as exc:
            resultado.pendientes += 1
            log.warning("Se ha copiado %s, pero no se pudo borrar el original (%s).", origen, exc)
    for raiz in (documentos, usuario):
        _borrar_vacias(raiz)
    return resultado


def _borrar_vacias(raiz: Path) -> None:
    programa = system.carpeta_app().resolve()
    for carpeta, _, _ in os.walk(raiz, topdown=False):
        if Path(carpeta).resolve().is_relative_to(programa):
            continue
        try:
            os.rmdir(carpeta)  # solo si está vacía
        except OSError:
            pass
