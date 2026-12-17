"""Arranque de PyLore: servidor local en 127.0.0.1 + ventana propia (o el navegador como reserva).

- Instancia única: si PyLore ya está abierto, solo se trae su interfaz (abre el navegador).
- Ventana propia con Qt WebEngine (pywebview). Antes de crearla se comprueba en un subproceso que
  Qt puede arrancar (en algunos Linux faltan bibliotecas y Qt aborta el proceso sin avisar); si no
  puede, la interfaz se abre en el navegador del sistema.
- `PYLORE_NAVEGADOR=1` o `--navegador` fuerzan el modo navegador.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from . import ID_APP, NOMBRE_APP, __version__, logs, system
from .i18n import tr

log = logging.getLogger(__name__)

# PYLORE_PUERTO permite abrir una segunda instancia (pruebas) sin chocar con la que está en uso.
PUERTO_PREFERIDO = int(os.environ.get("PYLORE_PUERTO") or 8765)


def _es_nuestro(puerto: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/api/salud", timeout=1.5) as r:  # noqa: S310
            return json.load(r).get("app") == ID_APP
    except Exception:  # noqa: BLE001
        return False


def _libre(puerto: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if not sys.platform.startswith("win"):
            # Igual que uvicorn: permite reutilizar un puerto que acaba de cerrarse (TIME_WAIT).
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", puerto))
            return True
        except OSError:
            return False


def elegir_puerto() -> tuple[int, bool]:
    """Devuelve (puerto, ya_en_marcha)."""
    for p in range(PUERTO_PREFERIDO, PUERTO_PREFERIDO + 25):
        if _es_nuestro(p):
            return p, True
        if _libre(p):
            return p, False
    raise RuntimeError(f"No hay ningún puerto libre entre {PUERTO_PREFERIDO} y {PUERTO_PREFERIDO + 24}.")


def comprobar_ventana() -> int:
    """Se ejecuta en un subproceso: 0 si Qt WebEngine puede crear una aplicación gráfica."""
    try:
        from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        from PyQt6.QtWidgets import QApplication

        QApplication(sys.argv[:1])
        return 0
    except Exception:  # noqa: BLE001
        return 1


def ventana_disponible() -> bool:
    if os.environ.get("PYLORE_NAVEGADOR") == "1":
        return False
    try:
        import webview  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    orden = [sys.executable, "--comprobar-ventana"] if system.esta_empaquetado() else [sys.executable, "-m", "pylore", "--comprobar-ventana"]
    try:
        r = subprocess.run(orden, capture_output=True, timeout=30, check=False)  # noqa: S603
        if r.returncode != 0:
            log.warning("La ventana propia no está disponible (código %s): se usará el navegador. %s",
                        r.returncode, r.stderr.decode(errors="replace")[-500:])
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("No se pudo comprobar la ventana propia (%s): se usará el navegador.", exc)
        return False


def _notificar_sistema(titulo: str, cuerpo: str) -> None:
    if sys.platform.startswith("linux") and shutil.which("notify-send"):
        icono = system.recurso("resources", "icon.png")
        subprocess.Popen(["notify-send", "-a", NOMBRE_APP, "-i", str(icono), titulo, cuerpo],  # noqa: S603, S607
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _preparar_motor_en_segundo_plano() -> None:
    def tarea():
        try:
            from .engine.pipeline import motor

            motor().preparar()
        except Exception:  # noqa: BLE001
            log.exception("No se pudo preparar el motor por adelantado (se reintentará al traducir).")

    threading.Thread(target=tarea, name="precarga-motor", daemon=True).start()


_TIPOS_DE_ARCHIVO = {".epub": "Libros electrónicos (*.epub)", ".zip": "Archivos ZIP (*.zip)", ".pdf": "Documentos PDF (*.pdf)"}


def tipos_de_archivo(nombre: str) -> str:
    """Filtro del diálogo «Guardar como» según la extensión del archivo que se guarda."""
    return _TIPOS_DE_ARCHIVO.get(Path(nombre).suffix.lower(), "Todos los archivos (*.*)")


def main(abrir_navegador: bool = True, ventana: bool = True) -> int:
    # En ejecutables sin consola (PyInstaller --windowed) stdout/stderr pueden ser None.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

    system.configurar_cache_modelos()
    logs.configurar_registro(system.ruta_log(), consola=sys.stdout.isatty())
    logs.activar_volcado_fallos(system.ruta_log())
    log.info("=== %s %s (%s) ===", NOMBRE_APP, __version__, sys.platform)

    puerto, en_marcha = elegir_puerto()
    url = f"http://127.0.0.1:{puerto}/"
    if en_marcha:
        log.info("PyLore ya estaba abierto en %s; se abre su interfaz.", url)
        if abrir_navegador:
            system.abrir_url(url)
        return 0

    # Una actualización descargada con «Más tarde» se instala ahora, antes de abrir nada: se abre la
    # consola «PyLore se está actualizando…» y la versión nueva arranca sola al terminar.
    from . import updater

    if updater.instalar_al_arrancar():
        log.info("Se cierra PyLore para instalar la actualización pendiente.")
        return 0

    system.marcar_en_marcha()

    import uvicorn

    from . import migracion
    from .jobs import GestorTrabajos
    from .web.server import crear_app

    migracion.reubicar()  # la portable movida de sitio: antes de leer la cola
    gestor = GestorTrabajos()
    gestor.al_terminar.append(
        lambda t: _notificar_sistema(
            f"PyLore: «{t.nombre}»", t.mensaje or (tr("Traducción terminada.") if t.estado.value == "terminado" else t.estado.value)
        )
    )
    gestor.iniciar()
    app = crear_app(gestor, puerto)
    servidor = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=puerto, log_config=None, access_log=False, timeout_graceful_shutdown=2)
    )
    app.state.servidor = servidor
    _preparar_motor_en_segundo_plano()

    usar_ventana = ventana and abrir_navegador and ventana_disponible()
    if not usar_ventana:
        if abrir_navegador:
            threading.Thread(target=_abrir_navegador_cuando_listo, args=(servidor, url), daemon=True).start()
        log.info("Interfaz disponible en %s", url)
        try:
            servidor.run()
        finally:
            gestor.detener()
            log.info("PyLore cerrado.")
        return 0

    hilo_servidor = threading.Thread(target=servidor.run, name="servidor-web", daemon=True)
    hilo_servidor.start()
    for _ in range(200):
        if servidor.started:
            break
        time.sleep(0.05)
    try:
        _abrir_ventana(url, app, gestor)
    finally:
        gestor.detener()
        servidor.should_exit = True
        hilo_servidor.join(timeout=5)
        log.info("PyLore cerrado.")
    return 0


def _abrir_navegador_cuando_listo(servidor, url: str) -> None:
    for _ in range(200):
        if getattr(servidor, "started", False):
            break
        time.sleep(0.1)
    if not system.abrir_url(url):
        log.warning("No se pudo abrir el navegador automáticamente. Abre esta dirección: %s", url)


def _registrar_error_de_ventana(tipo, valor, traza) -> None:
    """PyQt6 cierra el programa entero ante cualquier excepción sin capturar en la ventana (llama a
    qFatal). Con un sys.excepthook propio se registra el error y la aplicación sigue funcionando."""
    log.error("Error sin capturar en la ventana", exc_info=(tipo, valor, traza))


def _parchear_permisos_qt() -> None:
    """Corrige pywebview 6.2.1 con PyQt6 ≥ 6.10.

    Su `WebPage.onFeaturePermissionRequested` llama a `setFeaturePermission(url, feature, 1|2)` con
    un entero donde PyQt6 exige `QWebEnginePage.PermissionPolicy`: el TypeError cerraba PyLore en
    cuanto la página pedía un permiso (p. ej. notificaciones, al primer clic). PyLore no necesita
    cámara, micrófono ni notificaciones de la página (los avisos los da el sistema): se deniegan todos.
    """
    try:
        from PyQt6.QtWebEngineCore import QWebEnginePage
        from webview.platforms import qt as webview_qt
    except Exception:  # noqa: BLE001 - otro backend o versión: no hay nada que corregir
        return
    pagina = getattr(getattr(webview_qt, "BrowserView", None), "WebPage", None)
    if pagina is None or not hasattr(pagina, "onFeaturePermissionRequested"):
        return

    def denegar(self, origen, permiso) -> None:
        try:
            self.setFeaturePermission(origen, permiso, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser)
        except Exception:  # noqa: BLE001
            log.exception("No se pudo responder a la petición de permiso de la página")

    pagina.onFeaturePermissionRequested = denegar


def preguntar_al_cerrar(gestor) -> bool:
    """¿Hay que preguntar antes de cerrar la ventana? Solo si hay traducciones en marcha y el cierre no
    lo ha pedido ya PyLore («Cerrar» o «Actualizar», que preguntan antes y paran la cola): una sola pregunta."""
    return not gestor.detenido and gestor.ocupado()


def _abrir_ventana(url: str, app, gestor) -> None:
    import webview

    sys.excepthook = _registrar_error_de_ventana
    _parchear_permisos_qt()
    log.info("Abriendo la ventana de PyLore (%s)", url)
    ventana = webview.create_window(
        NOMBRE_APP, url, width=1320, height=900, min_size=(900, 620), text_select=True, background_color="#f6f4ef"
    )

    def dialogo_guardar(nombre: str) -> str | None:
        tipos = (tipos_de_archivo(nombre),)
        r = ventana.create_file_dialog(webview.FileDialog.SAVE, save_filename=nombre, file_types=tipos)
        if not r:
            return None
        return r if isinstance(r, str) else r[0]

    def al_cerrar() -> bool:
        if preguntar_al_cerrar(gestor):
            return bool(ventana.create_confirmation_dialog(
                tr("Cerrar PyLore"), tr("Hay traducciones en marcha. Lo traducido se guarda: al volver a abrir PyLore, "
                                        "pulsa «▶ Seguir» para continuar donde se quedaron. ¿Cerrar?")
            ))
        return True

    def dialogo_carpeta() -> str | None:
        r = ventana.create_file_dialog(webview.FileDialog.FOLDER)
        if not r:
            return None
        return r if isinstance(r, str) else r[0]

    app.state.dialogo_guardar = dialogo_guardar
    app.state.dialogo_carpeta = dialogo_carpeta
    app.state.al_apagar = ventana.destroy
    ventana.events.closing += al_cerrar
    almacen = system.carpeta_usuario() / "window"
    almacen.mkdir(parents=True, exist_ok=True)
    icono = system.recurso("resources", "icon.png")
    webview.start(gui="qt", private_mode=False, storage_path=str(almacen), icon=str(icono) if Path(icono).is_file() else None)


if __name__ == "__main__":
    raise SystemExit(main())
