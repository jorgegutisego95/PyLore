"""Servidor web local (solo 127.0.0.1) para la interfaz gráfica.

Seguridad básica para un servidor local:
- Solo escucha en 127.0.0.1.
- Rechaza peticiones cuyo `Host` no sea 127.0.0.1/localhost (protege contra DNS rebinding).
- Las peticiones que cambian algo exigen la cabecera `X-Traductor: 1`, que una web ajena no
  puede enviar sin permiso CORS (protege contra CSRF).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import platform
import re
import shutil
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import ID_APP, NOMBRE_APP, __version__, config, credentials, i18n, logs, migracion, pdftools, system, usage
from .. import glossary as glosario_mod
from ..engine.pipeline import OpcionesTraduccion
from ..i18n import N_, tr
from ..jobs import GestorTrabajos
from ..providers import ErrorProveedor, crear_cliente, listar_modelos, obtener_proveedor, proveedores_disponibles
from ..providers.base import Credenciales, Secreto, TipoCredencial

log = logging.getLogger(__name__)

CABECERA_CSRF = "x-pylore"


def _opciones(datos: dict) -> OpcionesTraduccion:
    salida = datos.get("salida", "ambas")
    if salida not in ("mono", "bilingue", "ambas"):
        raise HTTPException(400, N_("Tipo de salida no válido."))
    ocr = datos.get("ocr", "auto")
    if ocr not in ("auto", "si", "no"):
        raise HTTPException(400, N_("Modo OCR no válido."))
    lang = (datos.get("lang_in") or "auto").strip().lower()
    if not re.fullmatch(r"auto|[a-z]{2,3}(-[a-z]{2,4})?", lang):
        raise HTTPException(400, N_("Código de idioma no válido."))
    try:
        destino = i18n.destino(datos.get("lang_out")).codigo
    except ValueError as exc:
        raise HTTPException(400, N_("Idioma de destino no admitido.")) from exc
    paginas = (datos.get("paginas") or "").strip() or None
    if paginas and not re.fullmatch(r"[\d,\- ]+", paginas):
        raise HTTPException(400, N_("El rango de páginas solo puede tener números, comas y guiones (p. ej. 1-3,5)."))
    return OpcionesTraduccion(
        lang_in=lang,
        lang_out=destino,
        paginas=paginas,
        salida=salida,
        usar_glosario=bool(datos.get("usar_glosario", True)),
        ocr=ocr,
        forzar=bool(datos.get("forzar", False)),
        bilingue_alterno=bool(datos.get("bilingue_alterno", False)),
        traduccion_primero=bool(datos.get("traduccion_primero", False)),
    )


def _nombre_seguro(nombre: str) -> str:
    base = Path(nombre.replace("\\", "/")).name
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .") or "documento.pdf"
    if not base.lower().endswith(".pdf"):
        base += ".pdf"
    return base[:180]


def _guardar_subida(subida: UploadFile, carpeta: Path) -> Path:
    """Guarda el PDF en la biblioteca sin pisar otro distinto con el mismo nombre."""
    carpeta.mkdir(parents=True, exist_ok=True)
    temporal = carpeta / f".subiendo-{os.getpid()}-{threading.get_ident()}.part"
    h = hashlib.sha256()
    with temporal.open("wb") as fh:
        primero = True
        while trozo := subida.file.read(1024 * 1024):
            if primero and not trozo.startswith(b"%PDF"):
                fh.close()
                temporal.unlink(missing_ok=True)
                raise HTTPException(400, tr("«{nombre}» no es un PDF.", nombre=subida.filename))
            primero = False
            h.update(trozo)
            fh.write(trozo)
    nombre = _nombre_seguro(subida.filename or "documento.pdf")
    destino = carpeta / nombre
    n = 2
    while destino.exists():
        if hashlib.sha256(destino.read_bytes()).hexdigest() == h.hexdigest():
            temporal.unlink(missing_ok=True)
            return destino  # mismo archivo ya subido antes: se reutiliza (y su traducción)
        destino = carpeta / f"{Path(nombre).stem} ({n}).pdf"
        n += 1
    temporal.replace(destino)
    return destino


def _abrir_en_sistema(ruta: Path) -> None:
    system.abrir_ruta(ruta)


def _unidades_windows() -> list[dict]:
    import string

    return [{"nombre": f"{letra}:\\", "ruta": f"{letra}:\\", "tipo": "carpeta"} for letra in string.ascii_uppercase if Path(f"{letra}:\\").exists()]


def recoger_pdfs(rutas_entrada: list[str], recursivo: bool) -> list[Path]:
    encontrados: list[Path] = []
    vistos: set[Path] = set()
    for r in rutas_entrada:
        p = Path(r).expanduser()
        if p.is_file() and p.suffix.lower() == ".pdf" and not system.es_salida_generada(p):
            candidatos = [p]
        elif p.is_dir():
            it = p.rglob("*") if recursivo else p.glob("*")
            candidatos = sorted(x for x in it if x.is_file() and x.suffix.lower() == ".pdf" and not system.es_salida_generada(x))
        else:
            candidatos = []
        for c in candidatos:
            c = c.resolve()
            if c not in vistos:
                vistos.add(c)
                encontrados.append(c)
    return encontrados


def crear_app(gestor: GestorTrabajos | None = None, puerto: int = 8765) -> FastAPI:
    gestor = gestor or GestorTrabajos()
    app = FastAPI(title=NOMBRE_APP, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.gestor = gestor
    app.state.servidor = None  # lo rellena iniciar.py (para «Cerrar programa»)
    app.state.dialogo_guardar = None  # en la ventana propia: función (nombre) -> ruta elegida o None
    app.state.al_apagar = None  # en la ventana propia: cierra la ventana
    app.state.dialogo_carpeta = None  # en la ventana propia: función () -> carpeta elegida o None
    app.state.migracion_respondida = False  # la ventana de migrar se enseña una vez por sesión
    cache_paginas: dict[tuple, bytes | dict] = {}  # imágenes de página y su capa de texto
    # PyMuPDF no admite que varios hilos lo usen a la vez (puede cerrar el programa sin aviso), y FastAPI
    # atiende en paralelo las páginas que pide la vista previa: se dibujan de una en una.
    cerrojo_pdf = threading.Lock()
    abiertos: dict[str, tuple[tuple, object]] = {}  # PDF de la vista previa abiertos desde memoria

    def _abierto(ruta: Path):
        """El PDF ya abierto, si no ha cambiado desde la última petición (abrirlo costaba en cada página).
        Se abre desde memoria: en Windows, un archivo abierto no se puede sustituir mientras se traduce.
        Hay que llamarla con `cerrojo_pdf`."""
        import pymupdf

        estado = ruta.stat()
        firma = (estado.st_mtime, estado.st_size)
        guardado = abiertos.get(str(ruta))
        if guardado and guardado[0] == firma:
            return guardado[1]
        if guardado:
            guardado[1].close()
        while len(abiertos) >= 3:
            abiertos.pop(next(iter(abiertos)))[1].close()
        doc = pymupdf.open(stream=ruta.read_bytes(), filetype="pdf")
        abiertos[str(ruta)] = (firma, doc)
        return doc
    i18n.fijar_idioma(config.cargar_ajustes().idioma_interfaz)
    from .. import updater

    actualizador = updater.Actualizador()
    app.state.actualizador = actualizador
    actualizador.limpiar_restos()
    hosts_validos = {f"127.0.0.1:{puerto}", f"localhost:{puerto}", "127.0.0.1", "localhost", "testserver"}

    @app.middleware("http")
    async def seguridad(request: Request, call_next):
        if request.headers.get("host", "") not in hosts_validos:
            return JSONResponse({"detail": tr("Host no permitido.")}, status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CABECERA_CSRF) != "1":
            return JSONResponse({"detail": tr("Petición no permitida.")}, status_code=403)
        respuesta = await call_next(request)
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        respuesta.headers.setdefault("Cache-Control", "no-store")
        return respuesta

    @app.exception_handler(Exception)
    async def error_inesperado(_request: Request, exc: Exception):
        log.exception("Error en la interfaz web: %s", exc)
        return JSONResponse({"detail": tr("Ha ocurrido un error inesperado. Los detalles están en el registro.")}, status_code=500)

    estaticos = system.recurso("web", "static")
    app.mount("/static", StaticFiles(directory=str(estaticos)), name="static")

    @app.get("/")
    def inicio():
        return FileResponse(estaticos / "index.html")

    @app.get("/api/i18n.js")
    def textos_interfaz():
        """Idioma y catálogo de la interfaz, como script: se carga antes que app.js (sin parpadeo)."""
        idioma = i18n.idioma_actual()
        cuerpo = (f"window.PYLORE_IDIOMA={json.dumps(idioma)};"
                  f"window.PYLORE_TEXTOS={json.dumps(i18n.catalogo(idioma), ensure_ascii=False)};")
        return Response(cuerpo, media_type="application/javascript", headers={"Cache-Control": "no-store"})

    @app.exception_handler(HTTPException)
    async def error_traducido(request: Request, exc: HTTPException):
        detalle = tr(exc.detail) if isinstance(exc.detail, str) else exc.detail
        return JSONResponse({"detail": detalle}, status_code=exc.status_code, headers=exc.headers)

    @app.get("/api/salud")
    def salud():
        return {"app": ID_APP, "version": __version__}

    def _estado_proveedores() -> list[dict]:
        return [obtener_proveedor(p).estado() for p in proveedores_disponibles()]

    def _estado_migracion(ajustes: config.Ajustes) -> dict:
        hay = migracion.hay_datos()
        return {"disponible": migracion.disponible(), "hay_datos": hay, "importar": migracion.puede_importar(),
                "preguntar": hay and ajustes.avisar_migracion and not app.state.migracion_respondida}

    @app.post("/api/migracion/importar")
    def importar_portable(datos: dict = Body(...)):  # noqa: B008 - así declara FastAPI el cuerpo
        """La versión instalada copia los datos de una portable. Sin `carpeta`, se elige con el selector del
        sistema; en el navegador no lo hay y se responde `pedir` para que la interfaz pida la ruta."""
        if not migracion.puede_importar():
            raise HTTPException(400, tr("Solo la versión instalada puede importar de una portable."))
        carpeta = str(datos.get("carpeta") or "").strip().strip('"')
        if not carpeta:
            if app.state.dialogo_carpeta is None:
                return {"pedir": True}
            carpeta = app.state.dialogo_carpeta()
            if not carpeta:
                return {"cancelado": True}
        try:
            resultado = gestor.cambiar_datos(lambda: migracion.importar(Path(carpeta)))
        except ValueError as exc:
            raise HTTPException(400, tr(str(exc))) from exc
        except RuntimeError as exc:
            raise HTTPException(409, tr("Hay traducciones en marcha: espera a que terminen o cancélalas antes de migrar.")) from exc
        except OSError as exc:
            log.exception("No se pudieron importar los datos")
            raise HTTPException(500, tr("No se pudo importar y no se ha cambiado nada. Comprueba que hay espacio en "
                                        "disco y que los PDF no están abiertos.")) from exc
        i18n.fijar_idioma(config.cargar_ajustes().idioma_interfaz)
        return {"ok": True, "movidos": resultado.movidos}

    @app.post("/api/migracion")
    def responder_migracion(datos: dict = Body(...)):  # noqa: B008 - así declara FastAPI el cuerpo
        """Respuesta a la ventana de la versión portable (o el botón de Ajustes): `migrar` trae los datos de
        la instalable o de versiones anteriores; `comprobar` es la casilla «Comprobar en cada inicio»."""
        if not migracion.disponible():
            raise HTTPException(400, tr("Solo la versión portable puede traer los datos de otra."))
        resultado = None
        if datos.get("migrar"):
            try:
                resultado = gestor.cambiar_datos(migracion.migrar)
            except RuntimeError as exc:
                raise HTTPException(409, tr("Hay traducciones en marcha: espera a que terminen o cancélalas antes de migrar.")) from exc
            except OSError as exc:
                log.exception("No se pudieron migrar los datos")
                raise HTTPException(500, tr("No se pudo migrar y no se ha cambiado nada. Comprueba que hay espacio en "
                                            "disco y que los PDF no están abiertos.")) from exc
        ajustes = config.cargar_ajustes()
        ajustes.avisar_migracion = bool(datos.get("comprobar", True))
        config.guardar_ajustes(ajustes)
        i18n.fijar_idioma(ajustes.idioma_interfaz)
        app.state.migracion_respondida = True
        return {"ok": True, "movidos": resultado.movidos if resultado else 0,
                "pendientes": resultado.pendientes if resultado else 0}

    @app.get("/api/estado")
    def estado():
        ajustes = config.cargar_ajustes()
        proveedores = _estado_proveedores()
        principal = next((p for p in proveedores if p["proveedor"] == ajustes.proveedor), {"configurado": False})
        return {
            "app": NOMBRE_APP,
            "version_app": __version__,
            "idiomas": i18n.catalogo_idiomas(),
            "sistema": platform.system(),
            "ajustes": asdict(ajustes),
            "proveedor": principal,
            "proveedores": proveedores,
            "hay_llavero": credentials.hay_llavero(),
            "ventana_propia": app.state.dialogo_guardar is not None,
            "biblioteca": str(system.carpeta_biblioteca()),
            "aviso_disco": comprobar_espacio(system.carpeta_usuario()),
            "migracion": _estado_migracion(ajustes),
            **gestor.instantanea(),
        }

    @app.get("/api/eventos")
    def eventos():
        def flujo():
            version = -1
            while not gestor.detenido:
                nueva = gestor.esperar_cambio(version, timeout=15)
                if nueva != version:
                    version = nueva
                    yield f"data: {json.dumps(gestor.instantanea(), ensure_ascii=False, default=str)}\n\n"
                else:
                    yield ": latido\n\n"

        return StreamingResponse(flujo(), media_type="text/event-stream")

    @app.post("/api/subir")
    def subir(archivos: list[UploadFile] = File(...), opciones: str = Form("{}"), confirmar: str = Form("1")):  # noqa: B008 - forma habitual de FastAPI
        """Por defecto los PDF quedan «pendientes de confirmar» (confirmar=0: a la cola directamente)."""
        opts = _opciones(json.loads(opciones or "{}"))
        anadidos = []
        for a in archivos:
            if not (a.filename or "").lower().endswith(".pdf"):
                continue
            ruta = _guardar_subida(a, system.carpeta_biblioteca())
            anadidos.append(gestor.anadir(ruta, opts, confirmar=confirmar != "0").id)
        if not anadidos:
            raise HTTPException(400, N_("No se ha recibido ningún PDF."))
        return {"anadidos": anadidos}

    @app.post("/api/traducir-rutas")
    async def traducir_rutas(request: Request):
        datos = await request.json()
        opts = _opciones(datos.get("opciones", {}))
        pdfs = recoger_pdfs(list(datos.get("rutas", [])), bool(datos.get("recursivo", False)))
        if not pdfs:
            raise HTTPException(400, N_("No se han encontrado PDFs en lo que has elegido."))
        confirmar = bool(datos.get("confirmar", True))
        return {"anadidos": [gestor.anadir(p, opts, confirmar=confirmar).id for p in pdfs]}

    async def _sobrescribir(request: Request) -> bool:
        """Cuerpo opcional {"sobrescribir": true}: rehacer las traducciones que ya existían."""
        try:
            return bool((await request.json()).get("sobrescribir", False))
        except ValueError:
            return False

    @app.post("/api/trabajos/{id_trabajo}/confirmar")
    async def confirmar_trabajo(id_trabajo: str, request: Request):
        if not gestor.confirmar([id_trabajo], sobrescribir=await _sobrescribir(request)):
            raise HTTPException(409, N_("Ese trabajo ya no está pendiente de confirmar."))
        return {"ok": True}

    @app.post("/api/cola/confirmar-todo")
    async def confirmar_todo(request: Request):
        return {"confirmados": gestor.confirmar(sobrescribir=await _sobrescribir(request))}

    @app.get("/api/explorar")
    def explorar(ruta: str = ""):
        if not ruta:
            if sys.platform.startswith("win"):
                return {"ruta": "", "padre": None, "entradas": _unidades_windows()}
            ruta = str(Path.home())
        p = Path(ruta).expanduser()
        if not p.is_dir():
            raise HTTPException(404, N_("Esa carpeta no existe."))
        entradas = []
        try:
            for x in sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
                if x.name.startswith("."):
                    continue
                try:
                    if x.is_dir():
                        entradas.append({"nombre": x.name, "ruta": str(x), "tipo": "carpeta"})
                    elif x.suffix.lower() == ".pdf":
                        entradas.append({"nombre": x.name, "ruta": str(x), "tipo": "pdf", "tam": x.stat().st_size})
                except OSError:
                    continue
        except PermissionError as exc:
            raise HTTPException(403, N_("No tienes permiso para abrir esa carpeta.")) from exc
        padre = str(p.parent) if p.parent != p else ("" if sys.platform.startswith("win") else None)
        return {"ruta": str(p), "padre": padre, "entradas": entradas, "inicio": str(Path.home())}

    @app.post("/api/trabajos/{id_trabajo}/cambiar-modelo")
    def cambiar_modelo(id_trabajo: str):
        try:
            return {"aviso": gestor.cambiar_modelo(id_trabajo)}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/trabajos/{id_trabajo}/cancelar")
    def cancelar(id_trabajo: str):
        if not gestor.cancelar(id_trabajo):
            raise HTTPException(409, N_("Ese trabajo ya no se puede cancelar."))
        return {"ok": True}

    @app.delete("/api/trabajos/{id_trabajo}")
    def quitar(id_trabajo: str):
        gestor.quitar(id_trabajo)
        return {"ok": True}

    def _ruta_resultado(id_trabajo: str, tipo: str) -> Path:
        t = gestor.buscar_en_historial(id_trabajo)
        if not t:
            raise HTTPException(404, N_("No se encuentra ese trabajo."))
        if tipo in ("epub", "markdown"):
            return _libro(t, tipo)
        valor = {"mono": t.get("mono"), "bilingue": t.get("bilingue"), "original": t.get("pdf")}.get(tipo)
        if not valor or not Path(valor).is_file():
            raise HTTPException(404, N_("El archivo ya no existe (¿se ha movido o borrado?)."))
        return Path(valor)

    def _libro(t: dict, tipo: str) -> Path:
        """EPUB o Markdown (zip) del PDF traducido, junto a él; se rehace si el PDF es más reciente."""
        from .. import epub

        mono = Path(t.get("mono") or "")
        if not mono.is_file():
            raise HTTPException(404, N_("El archivo ya no existe (¿se ha movido o borrado?)."))
        destino = mono.with_suffix(".epub") if tipo == "epub" else mono.with_name(mono.stem + "-markdown.zip")
        if not destino.is_file() or destino.stat().st_mtime < mono.stat().st_mtime:
            opciones = t.get("opciones") or {}
            idioma = opciones.get("lang_out") or i18n.DESTINO_POR_DEFECTO
            original = Path(t.get("pdf") or "")
            paginas = None
            if original.is_file():
                try:  # solo las páginas traducidas: el resto del PDF sigue en el idioma original
                    paginas = pdftools.analizar_paginas(opciones.get("paginas"), pdftools.numero_paginas(original))
                except ValueError:
                    paginas = None
            titulo = Path(t.get("nombre") or mono.name).stem
            fuente = original if original.is_file() else None
            if tipo == "epub":
                epub.crear_epub(mono, destino, titulo, idioma, original=fuente, paginas=paginas)
            else:
                epub.crear_markdown(mono, destino, titulo, original=fuente, paginas=paginas)
        return destino

    @app.get("/api/trabajos/{id_trabajo}/descargar/{tipo}")
    def descargar(id_trabajo: str, tipo: str):
        ruta = _ruta_resultado(id_trabajo, tipo)
        tipo_mime = {".epub": "application/epub+zip", ".zip": "application/zip"}.get(ruta.suffix, "application/pdf")
        return FileResponse(ruta, media_type=tipo_mime, filename=ruta.name)

    @app.get("/api/trabajos/{id_trabajo}/ver/{tipo}")
    def ver(id_trabajo: str, tipo: str):
        ruta = _ruta_resultado(id_trabajo, tipo)
        return FileResponse(ruta, media_type="application/pdf", content_disposition_type="inline", filename=ruta.name)

    @app.post("/api/trabajos/{id_trabajo}/abrir-carpeta")
    def abrir_carpeta(id_trabajo: str):
        t = gestor.buscar_en_historial(id_trabajo)
        if not t:
            raise HTTPException(404, N_("No se encuentra ese trabajo."))
        carpeta = Path(t.get("mono") or t.get("bilingue") or t["pdf"]).parent
        if not carpeta.is_dir():
            carpeta = Path(t["pdf"]).parent
        try:
            _abrir_en_sistema(carpeta)
        except OSError as exc:
            log.warning("No se pudo abrir la carpeta %s: %s", carpeta, exc)
            raise HTTPException(500, tr("No se pudo abrir la carpeta. Está en: {ruta}", ruta=carpeta)) from exc
        return {"ok": True, "carpeta": str(carpeta)}

    @app.get("/api/historial")
    def historial():
        return {"historial": gestor.historial()}

    @app.delete("/api/historial")
    def borrar_historial():
        gestor.borrar_historial()
        return {"ok": True}

    @app.get("/api/ajustes")
    def leer_ajustes():
        return asdict(config.cargar_ajustes())

    @app.put("/api/ajustes")
    async def guardar_ajustes(request: Request):
        datos = await request.json()
        actuales = asdict(config.cargar_ajustes())
        actuales.update({k: v for k, v in datos.items() if k in actuales})
        try:
            nuevos = config.Ajustes(**actuales)
            for campo in ("concurrencia", "peticiones_por_minuto", "espera_maxima_peticion", "paginas_por_tramo"):
                setattr(nuevos, campo, int(getattr(nuevos, campo)))
            config.guardar_ajustes(nuevos)
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        i18n.fijar_idioma(nuevos.idioma_interfaz)
        return asdict(nuevos)

    @app.post("/api/ajustes/restablecer")
    def restablecer_ajustes():
        config.ruta_ajustes().unlink(missing_ok=True)
        ajustes = config.cargar_ajustes()
        i18n.fijar_idioma(ajustes.idioma_interfaz)
        return asdict(ajustes)

    @app.post("/api/ajustes/probar")
    async def probar_conexion(request: Request):
        """Hace UNA petición mínima para comprobar clave, modelo y nivel de razonamiento."""
        datos = await request.json() if int(request.headers.get("content-length") or 0) else {}
        a = config.cargar_ajustes()
        prov, modelo, nivel = datos.get("proveedor") or a.proveedor, datos.get("modelo") or a.modelo, datos.get("nivel") or a.nivel_razonamiento
        t0 = time.monotonic()
        try:
            r = crear_cliente(prov, modelo, nivel).generar("Responde únicamente con la palabra: listo")
        except ErrorProveedor as exc:
            log.warning("Prueba de conexión fallida: %s", exc)
            return {"ok": False, "mensaje": exc.mensaje_usuario}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True, "mensaje": tr("Conexión correcta con {modelo} ({s} s).", modelo=modelo, s=f"{time.monotonic() - t0:.1f}"), "respuesta": r.texto[:40]}

    # --- Proveedores y claves ---------------------------------------------------------
    @app.get("/api/proveedores")
    def proveedores():
        return {"proveedores": _estado_proveedores(), "hay_llavero": credentials.hay_llavero()}

    def _proveedor_o_404(id_proveedor: str):
        try:
            return obtener_proveedor(id_proveedor)
        except ValueError as exc:
            raise HTTPException(404, "Proveedor desconocido.") from exc

    @app.put("/api/proveedores/{id_proveedor}/clave")
    async def guardar_clave(id_proveedor: str, request: Request):
        """Comprueba la clave contra la API (listar modelos no gasta cuota) y la guarda en el llavero."""
        prov = _proveedor_o_404(id_proveedor)
        clave = str((await request.json()).get("clave", "")).strip()
        if not clave or len(clave) > 400 or any(c.isspace() for c in clave):
            raise HTTPException(400, N_("Pega la clave completa, sin espacios."))
        try:
            modelos = prov.listar_modelos(Credenciales(prov.info.id, TipoCredencial.API_KEY, Secreto(clave)))
        except ErrorProveedor as exc:
            log.warning("Clave rechazada para %s: %s", id_proveedor, type(exc).__name__)
            mensaje = exc.mensaje_usuario
            if type(exc).__name__ == "ErrorCredenciales":
                mensaje = N_("La clave no es válida. Comprueba que la has copiado entera y que está activa.")
            return JSONResponse({"ok": False, "mensaje": mensaje}, status_code=400)
        donde = credentials.guardar(prov.info.id, clave)
        return {"ok": True, "donde": donde, "modelos": modelos, "recomendado": prov.recomendar(modelos)}

    @app.delete("/api/proveedores/{id_proveedor}/clave")
    def borrar_clave(id_proveedor: str):
        prov = _proveedor_o_404(id_proveedor)
        credentials.borrar(prov.info.id)
        return {"ok": True, "estado": prov.estado()}

    @app.get("/api/proveedores/{id_proveedor}/modelos")
    def modelos(id_proveedor: str):
        prov = _proveedor_o_404(id_proveedor)
        try:
            modelos = listar_modelos(prov.info.id)
            return {"modelos": modelos, "recomendado": prov.recomendar(modelos)}
        except ErrorProveedor as exc:
            return JSONResponse({"modelos": list(prov.info.modelos_sugeridos), "mensaje": exc.mensaje_usuario}, status_code=200)

    @app.post("/api/abrir-url")
    async def abrir_url(request: Request):
        """Abre en el navegador del sistema solo enlaces conocidos (páginas oficiales de claves y ayuda)."""
        url = str((await request.json()).get("url", ""))
        permitidas = {p["url_claves"] for p in _estado_proveedores()} | {
            "https://github.com/jorgegutisego95/PyLore", "https://ai.dev/rate-limit",
            "https://aistudio.google.com/usage", "https://platform.openai.com/usage", "https://platform.claude.com/usage",
        }
        if url not in permitidas and not re.fullmatch(re.escape(updater.PAGINA_VERSIONES) + r"(latest|tag/v[0-9A-Za-z.\-]+)", url):
            raise HTTPException(400, N_("Enlace no permitido."))
        system.abrir_url(url)
        return {"ok": True}

    # --- Cola ---------------------------------------------------------------------------
    @app.post("/api/trabajos/{id_trabajo}/reintentar")
    def reintentar(id_trabajo: str):
        if gestor.reintentar(id_trabajo) is None:
            raise HTTPException(404, N_("No se encuentra ese trabajo."))
        return {"ok": True}

    @app.post("/api/trabajos/{id_trabajo}/reanudar")
    def reanudar(id_trabajo: str):
        if not gestor.reanudar_ahora(id_trabajo):
            raise HTTPException(409, N_("Ese trabajo no está esperando cuota."))
        return {"ok": True}

    @app.post("/api/trabajos/{id_trabajo}/auto-reanudar")
    async def auto_reanudar(id_trabajo: str, request: Request):
        if not gestor.fijar_auto_reanudar(id_trabajo, bool((await request.json()).get("activo", True))):
            raise HTTPException(404, N_("No se encuentra ese trabajo."))
        return {"ok": True}

    @app.get("/api/consumo")
    def ver_consumo():
        return usage.resumen()

    @app.post("/api/trabajos/{id_trabajo}/mover")
    async def mover(id_trabajo: str, request: Request):
        delta = int((await request.json()).get("delta", 0))
        gestor.mover(id_trabajo, max(-1000, min(1000, delta)))
        return {"ok": True}

    @app.post("/api/cola/pausa")
    async def pausa(request: Request):
        gestor.pausar(bool((await request.json()).get("pausada", False)))
        return {"ok": True, "pausada": gestor.pausada}

    @app.post("/api/trabajos/{id_trabajo}/abrir/{tipo}")
    def abrir_pdf(id_trabajo: str, tipo: str):
        _abrir_en_sistema(_ruta_resultado(id_trabajo, tipo))
        return {"ok": True}

    @app.post("/api/trabajos/{id_trabajo}/guardar-como/{tipo}")
    def guardar_como(id_trabajo: str, tipo: str):
        """Ventana propia: diálogo nativo «Guardar como» (en el navegador se usa la descarga normal)."""
        if app.state.dialogo_guardar is None:
            raise HTTPException(409, N_("Solo disponible en la ventana de PyLore."))
        origen = _ruta_resultado(id_trabajo, tipo)
        destino = app.state.dialogo_guardar(origen.name)
        if not destino:
            return {"ok": False}
        shutil.copyfile(origen, destino)
        return {"ok": True, "ruta": str(destino)}

    # --- Vista previa -----------------------------------------------------------------
    def _fuentes_vista(id_trabajo: str) -> tuple[Path, Path | None, list[int], dict]:
        t = gestor.buscar_en_historial(id_trabajo)
        if not t:
            raise HTTPException(404, N_("No se encuentra ese trabajo."))
        original = Path(t["pdf"])
        traducido = next((Path(v) for v in (t.get("mono"), t.get("parcial")) if v and Path(v).is_file()), None)
        hechas = list(t.get("paginas_hechas") or [])
        if traducido is not None and t.get("mono") and Path(t["mono"]) == traducido:
            try:
                total = pdftools.numero_paginas(original)
                hechas = pdftools.analizar_paginas((t.get("opciones") or {}).get("paginas"), total)
            except (ValueError, OSError):
                pass
        return original, traducido, hechas, t

    @app.get("/api/trabajos/{id_trabajo}/vista")
    def vista(id_trabajo: str):
        original, traducido, hechas, t = _fuentes_vista(id_trabajo)
        if not original.is_file():
            raise HTTPException(404, N_("El PDF original ya no existe."))
        import pymupdf

        with pymupdf.open(original) as doc:
            ancho_pagina = round(doc[0].rect.width, 1) if doc.page_count else 612.0
        return {
            "nombre": t.get("nombre"),
            "ancho_pagina": ancho_pagina,  # en puntos: el zoom del visor lo toma como 100 % (a 96 ppp)
            "paginas_documento": pdftools.numero_paginas(original),
            "paginas_traducidas": hechas,
            "hay_traduccion": traducido is not None,
            "paginas_marcadas": list((t.get("verificacion") or {}).get("sospechosas") or []),
            "estado": t.get("estado"),
            # Cambia al corregir un párrafo o retraducir una página: el visor pide entonces las
            # imágenes nuevas en vez de las que el navegador tenga guardadas.
            "version": f"{gestor.version}.{traducido.stat().st_mtime_ns if traducido else 0}",
        }

    @app.post("/api/trabajos/{id_trabajo}/retraducir-pagina")
    async def retraducir_pagina(id_trabajo: str, request: Request):
        try:
            datos = await request.json()
            pagina = int(datos.get("pagina"))
            t = gestor.retraducir_pagina(id_trabajo, pagina, datos.get("modelo") or None,
                                         fragmento=datos.get("fragmento"), indicaciones=datos.get("indicaciones"))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, tr(str(exc)) if str(exc) else N_("Página no válida.")) from exc
        return {"ok": True, "id": t.id}

    def _documento_corregible(id_trabajo: str, numero: int) -> tuple[Path, dict, list[int]]:
        original, traducido, hechas, t = _fuentes_vista(id_trabajo)
        mono = Path(t.get("mono") or "")
        if t.get("estado") != "terminado" or not mono.is_file() or traducido != mono:
            raise HTTPException(409, N_("Solo se puede corregir el texto de una traducción terminada."))
        if numero not in hechas:
            raise HTTPException(404, N_("Esta página aún no está traducida."))
        return mono, t, hechas

    @app.get("/api/trabajos/{id_trabajo}/parrafos/{numero}")
    def parrafos_pagina(id_trabajo: str, numero: int):
        """Párrafos de una página traducida (recuadro en puntos y texto en HTML) para corregirlos."""
        from .. import corrections

        mono, _t, _hechas = _documento_corregible(id_trabajo, numero)
        try:
            return corrections.parrafos(mono, numero)
        except ValueError as exc:
            raise HTTPException(404, N_("Esa página no existe.")) from exc

    async def _peticion_correccion(request: Request):
        """Página, recuadro, texto y formato de una petición de corregir o de ver cómo quedaría."""
        from .. import corrections

        datos = await request.json()
        try:
            numero = int(datos.get("pagina"))
            caja = [float(v) for v in datos.get("caja")][:4]
            texto = str(datos.get("html") or "")
            formato = corrections.Formato.de_datos(datos.get("formato"))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, N_("Petición no válida.")) from exc
        if len(caja) != 4:
            raise HTTPException(400, N_("Petición no válida."))
        return numero, caja, texto, formato

    def _error_de_correccion(exc: Exception, mono: Path) -> HTTPException:
        from .. import corrections

        if isinstance(exc, system.ArchivoBloqueado):
            return HTTPException(423, tr("No se pudo guardar: «{archivo}» está abierto en otro programa (por ejemplo, Acrobat). "
                                         "Ciérralo y vuelve a intentarlo.", archivo=mono.name))
        if isinstance(exc, corrections.TamanoNoCabe):
            return HTTPException(422, N_("El texto no cabe con ese tamaño de letra: prueba con uno más pequeño."))
        if isinstance(exc, corrections.TextoNoCabe):
            return HTTPException(422, N_("El texto no cabe en el hueco del párrafo ni reduciendo la letra: acórtalo un poco."))
        return HTTPException(409, N_("No se encuentra ese párrafo en la página (¿ha cambiado?)."))

    @app.post("/api/trabajos/{id_trabajo}/corregir/vista")
    async def vista_correccion(id_trabajo: str, request: Request):
        """Cómo quedaría el párrafo con ese texto y formato (imagen PNG), sin guardar nada."""
        from .. import corrections

        numero, caja, texto, formato = await _peticion_correccion(request)
        mono, _t, _hechas = _documento_corregible(id_trabajo, numero)
        try:
            png, tamano = await asyncio.to_thread(corrections.vista_previa, mono, numero, caja, texto, formato)
        except (ValueError, system.ArchivoBloqueado) as exc:
            raise _error_de_correccion(exc, mono) from exc
        return Response(png, media_type="image/png", headers={"X-Tamano": str(tamano), "Cache-Control": "no-store"})

    @app.post("/api/trabajos/{id_trabajo}/corregir")
    async def corregir_parrafo(id_trabajo: str, request: Request):
        """Sustituye el texto de un párrafo de la traducción (y la página del bilingüe), sin gastar cuota."""
        from .. import corrections

        numero, caja, texto, formato = await _peticion_correccion(request)
        mono, t, hechas = _documento_corregible(id_trabajo, numero)
        try:
            resultado = corrections.corregir(mono, numero, caja, texto, formato)
        except (ValueError, system.ArchivoBloqueado) as exc:
            raise _error_de_correccion(exc, mono) from exc
        bilingue = Path(t.get("bilingue") or "")
        resultado["bilingue"] = False
        if bilingue.is_file() and Path(t.get("pdf") or "").is_file():
            try:
                resultado["bilingue"] = corrections.rehacer_bilingue(
                    bilingue, Path(t["pdf"]), mono, numero, hechas, bool((t.get("opciones") or {}).get("traduccion_primero")))
            except Exception:  # noqa: BLE001 - el traducido ya está corregido; el bilingüe se queda como estaba
                log.exception("No se pudo rehacer la página %d del bilingüe.", numero)
        return resultado

    @app.get("/api/trabajos/{id_trabajo}/buscar")
    def buscar(id_trabajo: str, q: str = "", lado: str = "original"):
        """Apariciones de `q` (palabras completas) en el original o en la traducción, en orden de lectura,
        con sus recuadros para resaltarlas y la sección del manual en la que caen."""
        import pymupdf

        consulta = q.strip()
        if len(consulta) < 2:
            return {"consulta": consulta, "lado": lado, "resultados": []}
        original, traducido, hechas, _t = _fuentes_vista(id_trabajo)
        if not original.is_file():
            raise HTTPException(404, N_("El PDF original ya no existe."))
        with pymupdf.open(original) as doc:
            toc, total = doc.get_toc(simple=True), doc.page_count
        if lado == "traduccion":
            if traducido is None:
                return {"consulta": consulta, "lado": lado, "resultados": []}
            # El PDF traducido tiene el documento entero, con la numeración original.
            resultados = pdftools.buscar_en_pdf(traducido, consulta, hechas, toc)
        else:
            resultados = pdftools.buscar_en_pdf(original, consulta, list(range(1, min(total, 2000) + 1)), toc)
        return {"consulta": consulta, "lado": lado, "resultados": resultados}

    @app.get("/api/trabajos/{id_trabajo}/texto/{numero}")
    def texto_pagina(id_trabajo: str, numero: int, lado: str = "original"):
        """Palabras de la página con su posición: el visor las pone, invisibles, encima de la imagen para
        poder seleccionar y copiar texto."""
        original, traducido, hechas, _t = _fuentes_vista(id_trabajo)
        fuente = original
        if lado == "traducido":
            if traducido is None or numero not in hechas:
                raise HTTPException(404, N_("Esta página aún no está traducida."))
            fuente = traducido
        clave = ("texto", str(fuente), fuente.stat().st_mtime, numero)
        if clave not in cache_paginas:
            try:
                with cerrojo_pdf:
                    cache_paginas[clave] = pdftools.palabras_pagina(fuente, numero)
            except ValueError as exc:
                raise HTTPException(404, tr(str(exc))) from exc
            while len(cache_paginas) > 160:
                cache_paginas.pop(next(iter(cache_paginas)))
        return cache_paginas[clave]

    @app.get("/api/trabajos/{id_trabajo}/terminos")
    def terminos(id_trabajo: str):
        """Nombres propios que se repiten en el PDF y aún no están en el glosario (sin gastar cuota)."""
        _original, _traducido, _hechas, t = _fuentes_vista(id_trabajo)
        pdf = Path(t["pdf"])
        if not pdf.is_file():
            raise HTTPException(404, N_("El PDF original ya no existe."))
        opciones = t.get("opciones") or {}
        try:
            paginas = pdftools.analizar_paginas(opciones.get("paginas"), pdftools.numero_paginas(pdf))
        except ValueError:
            paginas = None
        conocidos = [e.original for e in glosario_mod.cargar_glosario(glosario_mod.rutas_glosario_para(pdf))]
        lang_out = opciones.get("lang_out") or i18n.DESTINO_POR_DEFECTO
        # Primero, la terminología que BabelDOC ya extrajo y tradujo durante la traducción (gratis).
        extraidos = [{"original": x["original"], "propuesta": x["traduccion"], "tipo": "babeldoc", "veces": 0}
                     for x in (t.get("terminos") or []) if x.get("original") and x["original"] not in conocidos]
        ya = {x["original"].lower() for x in extraidos}
        sugeridos = [x for x in glosario_mod.sugerir_terminos(pdf, paginas, conocidos) if x["original"].lower() not in ya]
        # Cómo quedó cada término en la traducción ya hecha (en local) y, para los que se tradujeron,
        # una propuesta del modelo en una sola petición. Sin traducción o sin cuota, se quedan vacíos
        # para que el usuario los rellene (antes se proponía el original: «Fate» → «Fate»).
        _o, traducido, hechas, _t = _fuentes_vista(id_trabajo)
        texto_o = texto_t = ""
        if traducido is not None and hechas:
            import pymupdf

            with pymupdf.open(pdf) as d_o, pymupdf.open(traducido) as d_t:
                comunes = [p for p in hechas[:400] if p <= min(d_o.page_count, d_t.page_count)]
                texto_o = " ".join(d_o[p - 1].get_text() for p in comunes)
                texto_t = " ".join(d_t[p - 1].get_text() for p in comunes)
        glosario_mod.clasificar_terminos(sugeridos, texto_o, texto_t)
        for x in sugeridos:
            x["propuesta"] = x["original"] if x["tipo"] == "igual" else ""
        pedir = [x for x in sugeridos if x["tipo"] != "igual"]
        if pedir:
            try:
                propuestas = glosario_mod.proponer_traducciones(pedir, opciones.get("lang_in") or "en", lang_out)
                for i, x in enumerate(pedir):
                    x["propuesta"] = propuestas.get(i, "")
            except Exception:  # noqa: BLE001 - sin propuesta, el usuario la escribe
                log.warning("No se pudo pedir la traducción de los términos sugeridos.", exc_info=True)
        return {"lang_out": lang_out, "nombre": t.get("nombre"), "terminos": extraidos + sugeridos}

    # --- Fuentes: la del original si está instalada; si no, el usuario elige entre las completas ---
    def _analizar_fuentes(id_trabajo: str) -> tuple[dict, list]:
        from ..engine import fonts

        t = gestor.buscar_en_historial(id_trabajo)
        if not t:
            raise HTTPException(404, N_("No se encuentra ese trabajo."))
        pdf = Path(t["pdf"])
        if not pdf.is_file():
            raise HTTPException(404, N_("El PDF original ya no existe."))
        opciones = t.get("opciones") or {}
        total = pdftools.numero_paginas(pdf)
        try:
            paginas = pdftools.analizar_paginas(opciones.get("paginas"), total)
        except ValueError:
            paginas = list(range(1, total + 1))
        return t, fonts.analizar(pdf, paginas, opciones.get("lang_out") or i18n.DESTINO_POR_DEFECTO)

    @app.get("/api/trabajos/{id_trabajo}/fuentes")
    def fuentes_trabajo(id_trabajo: str):
        """Las familias de letra del original y, para las que no están en el equipo, las instaladas que
        tienen todas las letras necesarias, de la más parecida a la menos (sin gastar cuota)."""
        from ..engine import fonts

        t, plan = _analizar_fuentes(id_trabajo)
        elegidas = config.cargar_ajustes().fuentes_elegidas
        propias = sorted(p.name for p in (system.carpeta_datos() / "fonts").glob("*") if p.suffix.lower() in (".ttf", ".otf"))
        familias = []
        for e in plan:
            opciones = [{"valor": f"sistema:{k}", "nombre": n, "parecido": v} for k, n, v in e.opciones[:12]]
            familias.append({
                "clave": e.clave, "nombre": fonts.nombre_familia(e.nombre), "letras": e.letras, "origen": e.origen,
                "instalada": e.origen == "instalada", "completa": e.completa, "ejemplo": (e.ejemplo or {}).get("texto", ""),
                "elegida": elegidas.get(e.clave, ""), "opciones": opciones,
                "propias": [{"valor": f"archivo:{n}", "nombre": n} for n in propias],
            })
        # Letras propias del idioma de destino, para verlas en las muestras («áéíóúñ¿¡» en español).
        base = ((t.get("opciones") or {}).get("lang_out") or i18n.DESTINO_POR_DEFECTO).split("-")[0].lower()
        letras = "".join(dict.fromkeys(fonts.LETRAS_DESTINO.get(base, "")))[:14]
        return {"nombre": t.get("nombre"), "familias": familias, "letras": letras}

    @app.get("/api/trabajos/{id_trabajo}/fuentes/{clave}/original")
    def fuente_original(id_trabajo: str, clave: str):
        """Imagen del trozo del original escrito con esa familia (tal cual se ve en el PDF)."""
        import pymupdf

        t, plan = _analizar_fuentes(id_trabajo)
        e = next((x for x in plan if x.clave == clave and x.ejemplo), None)
        if e is None:
            raise HTTPException(404, N_("No hay muestra de esa fuente."))
        with pymupdf.open(t["pdf"]) as doc:
            caja = pymupdf.Rect(e.ejemplo["caja"]) + (-2, 0, 2, 0)
            png = doc[e.ejemplo["pagina"] - 1].get_pixmap(matrix=pymupdf.Matrix(2.5, 2.5), clip=caja, alpha=False).tobytes("png")
        return Response(png, media_type="image/png")

    @app.get("/api/fuentes/muestra")
    def muestra_fuente(valor: str, texto: str = ""):
        """Una línea de texto escrita con una fuente candidata («sistema:<clave>» o «archivo:<nombre>»)."""
        from ..engine import fonts

        if not config.fuentes_validas({"x": valor}):
            raise HTTPException(400, N_("Fuente no válida."))
        ruta = fonts.ruta_de_eleccion(valor, fonts.indice_sistema(), system.carpeta_datos() / "fonts")
        if ruta is None:
            raise HTTPException(404, N_("Esa fuente ya no está en el equipo."))
        try:
            png = fonts.muestra_png(ruta, (texto or "")[:90] or "Aa Bb Cc 123 ÁÉÍÓÚ áéíóú ñ ¿?")
        except ValueError as exc:
            raise HTTPException(400, N_("No se puede leer ese archivo de letra.")) from exc
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @app.put("/api/fuentes/elegida")
    async def elegir_fuente(request: Request):
        """Recuerda la fuente elegida para una familia del original (vacío: la más parecida)."""
        datos = await request.json()
        familia, valor = str(datos.get("familia", "")), str(datos.get("valor", ""))
        ajustes = config.cargar_ajustes()
        elegidas = dict(ajustes.fuentes_elegidas)
        if valor:
            if not config.fuentes_validas({familia: valor}):
                raise HTTPException(400, N_("Fuente no válida."))
            elegidas[familia] = valor
        else:
            elegidas.pop(familia, None)
        ajustes.fuentes_elegidas = elegidas
        config.guardar_ajustes(ajustes)
        return {"elegidas": elegidas}

    @app.post("/api/fuentes/archivo")
    def subir_fuente(archivo: UploadFile = File(...)):  # noqa: B008 - forma habitual de FastAPI
        """Guarda un archivo de letra (.ttf u .otf) en data/fonts para poder elegirlo."""
        import pymupdf

        nombre = Path((archivo.filename or "").replace("\\", "/")).name
        nombre = re.sub(r"[^\w .()+-]", "_", nombre).strip(" .")
        nombre = Path(nombre).stem[:110].strip(" .") + Path(nombre).suffix.lower()  # sin perder la extensión
        if not nombre.lower().endswith((".ttf", ".otf")):
            raise HTTPException(400, N_("Elige un archivo de letra .ttf u .otf."))
        contenido = archivo.file.read(30 * 1024 * 1024 + 1)
        if len(contenido) > 30 * 1024 * 1024:
            raise HTTPException(400, N_("Ese archivo de letra es demasiado grande."))
        try:
            pymupdf.Font(fontbuffer=contenido)
        except Exception as exc:  # noqa: BLE001 - cualquier fallo al leerla: no es una fuente válida
            raise HTTPException(400, N_("No se puede leer ese archivo de letra.")) from exc
        carpeta = system.carpeta_datos() / "fonts"
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / nombre).write_bytes(contenido)
        return {"valor": f"archivo:{nombre}", "nombre": nombre}

    @app.get("/api/trabajos/{id_trabajo}/portada")
    def portada(id_trabajo: str, ancho: int = 180):
        """Miniatura de la cubierta (la primera página del traducido o, si no hay, del original)."""
        import pymupdf

        t = gestor.buscar_en_historial(id_trabajo)
        if not t:
            raise HTTPException(404, N_("No se encuentra ese trabajo."))
        fuente = next((Path(v) for v in (t.get("mono"), t.get("pdf")) if v and Path(v).is_file()), None)
        if fuente is None:
            raise HTTPException(404, N_("El archivo ya no existe (¿se ha movido o borrado?)."))
        ancho = max(60, min(600, ancho))
        clave = ("portada", str(fuente), fuente.stat().st_mtime, ancho)
        if clave not in cache_paginas:
            try:
                with cerrojo_pdf, pymupdf.open(fuente) as doc:
                    pag = doc[0]
                    escala = ancho / pag.rect.width
                    cache_paginas[clave] = pag.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=False).tobytes("jpeg", jpg_quality=80)
            except Exception as exc:  # noqa: BLE001 - PDF dañado o vacío: sin portada
                raise HTTPException(404, N_("Esa página no existe.")) from exc
            while len(cache_paginas) > 160:
                cache_paginas.pop(next(iter(cache_paginas)))
        return Response(cache_paginas[clave], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/trabajos/{id_trabajo}/pagina/{numero}")
    def pagina(id_trabajo: str, numero: int, lado: str = "original", ancho: int = 900):
        import pymupdf
        from fastapi.responses import Response

        original, traducido, hechas, _t = _fuentes_vista(id_trabajo)
        if lado == "traducido":
            if traducido is None or numero not in hechas:
                raise HTTPException(404, N_("Esta página aún no está traducida."))
            fuente = traducido
        else:
            fuente = original
        ancho = max(200, min(2400, ancho))
        clave = (str(fuente), fuente.stat().st_mtime, numero, ancho)
        if clave not in cache_paginas:
            with cerrojo_pdf:
                doc = _abierto(fuente)
                if not 1 <= numero <= doc.page_count:
                    raise HTTPException(404, N_("Esa página no existe."))
                pag = doc[numero - 1]
                escala = ancho / pag.rect.width
                # JPEG: siete veces más ligero que PNG y la mitad de tiempo en prepararlo.
                cache_paginas[clave] = pag.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=False).tobytes("jpeg", jpg_quality=90)
            while len(cache_paginas) > 80:
                cache_paginas.pop(next(iter(cache_paginas)))
        return Response(cache_paginas[clave], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=60"})

    # --- Glosario -----------------------------------------------------------------------
    @app.get("/api/glosario")
    def leer_glosario():
        ruta = system.ruta_glosario_usuario()
        entradas = glosario_mod.cargar_glosario([ruta])
        return {"ruta": str(ruta), "entradas": [{"original": e.original, "traduccion": e.traduccion, "idioma": e.idioma} for e in entradas]}

    @app.put("/api/glosario")
    async def guardar_glosario(request: Request):
        entradas = (await request.json()).get("entradas", [])
        limpias = []
        for e in entradas[:5000]:
            o, t = str(e.get("original", "")).strip(), str(e.get("traduccion", "")).strip()
            if o and t:
                try:
                    idioma = i18n.destino(e.get("idioma")).codigo
                except ValueError:
                    idioma = i18n.DESTINO_POR_DEFECTO
                limpias.append(glosario_mod.EntradaGlosario(o.replace(";", ","), t.replace(";", ","), idioma))
        ruta = glosario_mod.guardar_glosario(system.ruta_glosario_usuario(), limpias)
        return {"ok": True, "ruta": str(ruta), "total": len(limpias)}

    def _diagnostico() -> Path:
        import tempfile

        nombre = f"pylore-diagnostico-{__version__}-{time.strftime('%Y%m%d-%H%M')}.zip"
        trabajos = list(gestor.instantanea().get("trabajos") or []) + list(gestor.historial())
        return logs.crear_diagnostico(Path(tempfile.mkdtemp(prefix="pylore-diag-")) / nombre, system.ruta_log(),
                                      asdict(config.cargar_ajustes()), usage.resumen(), trabajos, __version__)

    @app.get("/api/diagnostico")
    def descargar_diagnostico():
        """Todo lo que hace falta para pedir ayuda, sin claves ni datos personales (ver `logs.crear_diagnostico`)."""
        ruta = _diagnostico()
        return FileResponse(ruta, media_type="application/zip", filename=ruta.name)

    @app.post("/api/diagnostico/guardar-como")
    def guardar_diagnostico():
        if app.state.dialogo_guardar is None:
            raise HTTPException(409, N_("Solo disponible en la ventana de PyLore."))
        ruta = _diagnostico()
        destino = app.state.dialogo_guardar(ruta.name)
        if not destino:
            return {"ok": False}
        shutil.copyfile(ruta, destino)
        return {"ok": True, "ruta": str(destino)}

    @app.post("/api/abrir-registro")
    def abrir_registro():
        _abrir_en_sistema(system.ruta_log())
        return {"ok": True}

    # --- Actualizaciones -------------------------------------------------------------------
    @app.get("/api/actualizacion")
    def ver_actualizacion(comprobar: bool = False, forzar: bool = False):
        """Estado del actualizador. `comprobar`: pregunta a GitHub (si el ajuste lo permite o `forzar`,
        que es el botón «Buscar actualizaciones»)."""
        if forzar or (comprobar and config.cargar_ajustes().buscar_actualizaciones):
            return actualizador.comprobar(forzar=forzar)
        return actualizador.publico()

    @app.post("/api/actualizacion/descargar")
    def descargar_actualizacion():
        try:
            return actualizador.descargar()
        except updater.ErrorActualizacion as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/actualizacion/aplicar")
    def aplicar_actualizacion():
        """«Sí, actualizar ahora»: lanza el instalador y cierra PyLore; la versión nueva se abre sola.
        Las traducciones en marcha quedan en pausa donde se quedaron (igual que al cerrar y abrir)."""
        try:
            actualizador.aplicar()
        except updater.ErrorActualizacion as exc:
            raise HTTPException(409, str(exc)) from exc
        return apagar()

    @app.post("/api/apagar")
    def apagar():
        gestor.detener()
        servidor = app.state.servidor
        if app.state.al_apagar is not None:
            threading.Timer(0.5, app.state.al_apagar).start()
        elif servidor is not None:
            threading.Timer(0.5, lambda: setattr(servidor, "should_exit", True)).start()
        return {"ok": True}

    return app


def comprobar_espacio(carpeta: Path, minimo_gb: float = 3.0) -> str | None:
    libre = shutil.disk_usage(carpeta).free / 1024**3
    if libre < minimo_gb:
        return tr("Queda poco espacio en disco ({libre} GB). La traducción necesita al menos {minimo} GB libres.", libre=f"{libre:.1f}", minimo=f"{minimo_gb:.0f}")
    return None
