"""Servidor web local (solo 127.0.0.1) para la interfaz gráfica.

Seguridad básica para un servidor local:
- Solo escucha en 127.0.0.1.
- Rechaza peticiones cuyo `Host` no sea 127.0.0.1/localhost (protege contra DNS rebinding).
- Las peticiones que cambian algo exigen la cabecera `X-Traductor: 1`, que una web ajena no
  puede enviar sin permiso CORS (protege contra CSRF).
"""

from __future__ import annotations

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

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import ID_APP, NOMBRE_APP, __version__, config, consumo, credenciales, idiomas, pdfutil, rutas, sistema, textos
from .. import glosario as glosario_mod
from ..motor.babeldoc_motor import OpcionesTraduccion
from ..proveedores import ErrorProveedor, crear_cliente, listar_modelos, obtener_proveedor, proveedores_disponibles
from ..proveedores.base import Credenciales, Secreto, TipoCredencial
from ..textos import N_, tr
from ..trabajos import GestorTrabajos

log = logging.getLogger("pylore.web")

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
        destino = idiomas.destino(datos.get("lang_out")).codigo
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
    sistema.abrir_ruta(ruta)


def _unidades_windows() -> list[dict]:
    import string

    return [{"nombre": f"{l}:\\", "ruta": f"{l}:\\", "tipo": "carpeta"} for l in string.ascii_uppercase if Path(f"{l}:\\").exists()]


def recoger_pdfs(rutas_entrada: list[str], recursivo: bool) -> list[Path]:
    encontrados: list[Path] = []
    vistos: set[Path] = set()
    for r in rutas_entrada:
        p = Path(r).expanduser()
        if p.is_file() and p.suffix.lower() == ".pdf" and not rutas.es_salida_generada(p):
            candidatos = [p]
        elif p.is_dir():
            it = p.rglob("*") if recursivo else p.glob("*")
            candidatos = sorted(x for x in it if x.is_file() and x.suffix.lower() == ".pdf" and not rutas.es_salida_generada(x))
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
    cache_paginas: dict[tuple, bytes] = {}
    textos.fijar_idioma(config.cargar_ajustes().idioma_interfaz)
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

    estaticos = rutas.recurso("web", "estatico")
    app.mount("/estatico", StaticFiles(directory=str(estaticos)), name="estatico")

    @app.get("/")
    def inicio():
        return FileResponse(estaticos / "index.html")

    @app.get("/api/i18n.js")
    def textos_interfaz():
        """Idioma y catálogo de la interfaz, como script: se carga antes que app.js (sin parpadeo)."""
        idioma = textos.idioma_actual()
        cuerpo = (f"window.PYLORE_IDIOMA={json.dumps(idioma)};"
                  f"window.PYLORE_TEXTOS={json.dumps(textos.catalogo(idioma), ensure_ascii=False)};")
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

    @app.get("/api/estado")
    def estado():
        ajustes = config.cargar_ajustes()
        proveedores = _estado_proveedores()
        principal = next((p for p in proveedores if p["proveedor"] == ajustes.proveedor), {"configurado": False})
        return {
            "app": NOMBRE_APP,
            "version_app": __version__,
            "idiomas": idiomas.catalogo(),
            "sistema": platform.system(),
            "ajustes": asdict(ajustes),
            "proveedor": principal,
            "proveedores": proveedores,
            "hay_llavero": credenciales.hay_llavero(),
            "ventana_propia": app.state.dialogo_guardar is not None,
            "biblioteca": str(rutas.carpeta_biblioteca()),
            "aviso_disco": comprobar_espacio(rutas.carpeta_usuario()),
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
    def subir(archivos: list[UploadFile] = File(...), opciones: str = Form("{}"), confirmar: str = Form("1")):
        """Por defecto los PDF quedan «pendientes de confirmar» (confirmar=0: a la cola directamente)."""
        opts = _opciones(json.loads(opciones or "{}"))
        anadidos = []
        for a in archivos:
            if not (a.filename or "").lower().endswith(".pdf"):
                continue
            ruta = _guardar_subida(a, rutas.carpeta_biblioteca())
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
        if tipo == "epub":
            return _epub(t)
        valor = {"mono": t.get("mono"), "bilingue": t.get("bilingue"), "original": t.get("pdf")}.get(tipo)
        if not valor or not Path(valor).is_file():
            raise HTTPException(404, N_("El archivo ya no existe (¿se ha movido o borrado?)."))
        return Path(valor)

    def _epub(t: dict) -> Path:
        """EPUB del PDF traducido, junto a él; se rehace si el PDF es más reciente."""
        from .. import epub

        mono = Path(t.get("mono") or "")
        if not mono.is_file():
            raise HTTPException(404, N_("El archivo ya no existe (¿se ha movido o borrado?)."))
        destino = mono.with_suffix(".epub")
        if not destino.is_file() or destino.stat().st_mtime < mono.stat().st_mtime:
            idioma = (t.get("opciones") or {}).get("lang_out") or idiomas.DESTINO_POR_DEFECTO
            epub.crear_epub(mono, destino, Path(t.get("nombre") or mono.name).stem, idioma)
        return destino

    @app.get("/api/trabajos/{id_trabajo}/descargar/{tipo}")
    def descargar(id_trabajo: str, tipo: str):
        ruta = _ruta_resultado(id_trabajo, tipo)
        tipo_mime = "application/epub+zip" if ruta.suffix == ".epub" else "application/pdf"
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
        textos.fijar_idioma(nuevos.idioma_interfaz)
        return asdict(nuevos)

    @app.post("/api/ajustes/restablecer")
    def restablecer_ajustes():
        config.ruta_ajustes().unlink(missing_ok=True)
        ajustes = config.cargar_ajustes()
        textos.fijar_idioma(ajustes.idioma_interfaz)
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
        return {"proveedores": _estado_proveedores(), "hay_llavero": credenciales.hay_llavero()}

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
        donde = credenciales.guardar(prov.info.id, clave)
        return {"ok": True, "donde": donde, "modelos": modelos, "recomendado": prov.elegir_ligero(modelos) or prov.info.modelo_recomendado}

    @app.delete("/api/proveedores/{id_proveedor}/clave")
    def borrar_clave(id_proveedor: str):
        prov = _proveedor_o_404(id_proveedor)
        credenciales.borrar(prov.info.id)
        return {"ok": True, "estado": prov.estado()}

    @app.get("/api/proveedores/{id_proveedor}/modelos")
    def modelos(id_proveedor: str):
        prov = _proveedor_o_404(id_proveedor)
        try:
            modelos = listar_modelos(prov.info.id)
            return {"modelos": modelos, "recomendado": prov.elegir_ligero(modelos) or prov.info.modelo_recomendado}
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
        if url not in permitidas:
            raise HTTPException(400, N_("Enlace no permitido."))
        sistema.abrir_url(url)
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
        return consumo.resumen()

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
                total = pdfutil.numero_paginas(original)
                hechas = pdfutil.analizar_paginas((t.get("opciones") or {}).get("paginas"), total)
            except (ValueError, OSError):
                pass
        return original, traducido, hechas, t

    @app.get("/api/trabajos/{id_trabajo}/vista")
    def vista(id_trabajo: str):
        original, traducido, hechas, t = _fuentes_vista(id_trabajo)
        if not original.is_file():
            raise HTTPException(404, N_("El PDF original ya no existe."))
        return {
            "nombre": t.get("nombre"),
            "paginas_documento": pdfutil.numero_paginas(original),
            "paginas_traducidas": hechas,
            "hay_traduccion": traducido is not None,
            "estado": t.get("estado"),
            "version": gestor.version,
        }

    @app.post("/api/trabajos/{id_trabajo}/retraducir-pagina")
    async def retraducir_pagina(id_trabajo: str, request: Request):
        try:
            pagina = int((await request.json()).get("pagina"))
            t = gestor.retraducir_pagina(id_trabajo, pagina)
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, tr(str(exc)) if str(exc) else N_("Página no válida.")) from exc
        return {"ok": True, "id": t.id}

    @app.get("/api/trabajos/{id_trabajo}/buscar")
    def buscar(id_trabajo: str, q: str = ""):
        """Páginas donde aparece `q` en el original y en la traducción (para el buscador del visor)."""
        import pymupdf

        consulta = q.strip()
        if len(consulta) < 2:
            return {"consulta": consulta, "resultados": []}
        original, traducido, hechas, _t = _fuentes_vista(id_trabajo)
        if not original.is_file():
            raise HTTPException(404, N_("El PDF original ya no existe."))
        encontrados: dict[int, dict] = {}

        def recorrer(ruta: Path, paginas: list[tuple[int, int]], lado: str) -> None:
            with pymupdf.open(ruta) as doc:
                for indice, numero in paginas:
                    if indice >= doc.page_count:
                        continue
                    texto = " ".join(doc[indice].get_text().split())
                    posiciones = [m.start() for m in re.finditer(re.escape(consulta), texto, re.IGNORECASE)]
                    if posiciones:
                        r = encontrados.setdefault(numero, {"pagina": numero, "original": 0, "traduccion": 0, "extracto": ""})
                        r[lado] = len(posiciones)
                        if not r["extracto"] or lado == "traduccion":
                            i = posiciones[0]
                            r["extracto"] = ("…" if i > 50 else "") + texto[max(0, i - 50):i + len(consulta) + 70] + "…"

        total = pdfutil.numero_paginas(original)
        recorrer(original, [(n - 1, n) for n in range(1, min(total, 2000) + 1)], "original")
        if traducido is not None:
            recorrer(traducido, list(enumerate(hechas)), "traduccion")
        return {"consulta": consulta, "resultados": sorted(encontrados.values(), key=lambda r: r["pagina"])[:300]}

    @app.get("/api/trabajos/{id_trabajo}/terminos")
    def terminos(id_trabajo: str):
        """Nombres propios que se repiten en el PDF y aún no están en el glosario (sin gastar cuota)."""
        _original, _traducido, _hechas, t = _fuentes_vista(id_trabajo)
        pdf = Path(t["pdf"])
        if not pdf.is_file():
            raise HTTPException(404, N_("El PDF original ya no existe."))
        opciones = t.get("opciones") or {}
        try:
            paginas = pdfutil.analizar_paginas(opciones.get("paginas"), pdfutil.numero_paginas(pdf))
        except ValueError:
            paginas = None
        conocidos = [e.original for e in glosario_mod.cargar_glosario(glosario_mod.rutas_glosario_para(pdf))]
        return {"lang_out": opciones.get("lang_out") or idiomas.DESTINO_POR_DEFECTO, "nombre": t.get("nombre"),
                "terminos": glosario_mod.sugerir_terminos(pdf, paginas, conocidos)}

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
            with pymupdf.open(fuente) as doc:
                if not 1 <= numero <= doc.page_count:
                    raise HTTPException(404, N_("Esa página no existe."))
                pag = doc[numero - 1]
                escala = ancho / pag.rect.width
                cache_paginas[clave] = pag.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=False).tobytes("png")
            while len(cache_paginas) > 80:
                cache_paginas.pop(next(iter(cache_paginas)))
        return Response(cache_paginas[clave], media_type="image/png", headers={"Cache-Control": "private, max-age=60"})

    # --- Glosario -----------------------------------------------------------------------
    @app.get("/api/glosario")
    def leer_glosario():
        ruta = rutas.ruta_glosario_usuario()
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
                    idioma = idiomas.destino(e.get("idioma")).codigo
                except ValueError:
                    idioma = idiomas.DESTINO_POR_DEFECTO
                limpias.append(glosario_mod.EntradaGlosario(o.replace(";", ","), t.replace(";", ","), idioma))
        ruta = glosario_mod.guardar_glosario(rutas.ruta_glosario_usuario(), limpias)
        return {"ok": True, "ruta": str(ruta), "total": len(limpias)}

    @app.post("/api/abrir-registro")
    def abrir_registro():
        _abrir_en_sistema(rutas.ruta_log())
        return {"ok": True}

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
