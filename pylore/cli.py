"""PyLore: punto de entrada (interfaz gráfica o línea de comandos).

- Sin argumentos (o con --web): abre la interfaz gráfica en el navegador.
- Con rutas de PDF o carpetas: traduce desde la línea de comandos (útil para pruebas).

Ejemplos:
    python -m pylore
    python -m pylore manual.pdf --paginas 1-2
    python -m pylore carpeta_de_manuales -r --salida mono
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pylore import i18n  # ligero: solo el catálogo


def _codigo_destino(valor: str) -> str:
    try:
        return i18n.destino(valor).codigo  # admite «pt-br», «zh_cn»…
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def crear_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pylore",
        description="Traduce manuales de rol en PDF a cualquier idioma conservando la maquetación.",
    )
    p.add_argument("rutas", nargs="*", help="PDF o carpetas con PDF. Sin rutas se abre la interfaz gráfica.")
    p.add_argument("--web", action="store_true", help="Abrir la interfaz gráfica (comportamiento por defecto sin rutas).")
    p.add_argument("--sin-navegador", action="store_true", help="Con --web: no abrir ni la ventana ni el navegador.")
    p.add_argument("--navegador", action="store_true", help="Usar el navegador del sistema en lugar de la ventana propia.")
    p.add_argument("--comprobar-ventana", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("-p", "--paginas", "--pages", dest="paginas", default=None, help="Páginas a traducir, p. ej. 1-2 o 1,4-6.")
    p.add_argument("-li", "--origen", "--lang-in", dest="origen", default="auto", help="Idioma de origen (en, fr, de…). Por defecto: auto.")
    p.add_argument("-lo", "--destino", "--lang-out", dest="destino", default=i18n.DESTINO_POR_DEFECTO, type=_codigo_destino,
                   choices=[i.codigo for i in i18n.DESTINOS], metavar="IDIOMA",
                   help="Idioma de destino: " + ", ".join(i.codigo for i in i18n.DESTINOS) + ". Por defecto: es.")
    p.add_argument("--salida", choices=["ambas", "mono", "bilingue"], default="ambas", help="PDF a generar (por defecto: ambas).")
    p.add_argument("--sin-glosario", action="store_true", help="No usar glossary.csv.")
    p.add_argument("-g", "--glosario", type=Path, default=None, help="Ruta a un glossary.csv concreto.")
    p.add_argument("-r", "--recursivo", action="store_true", help="Buscar PDF también en subcarpetas.")
    p.add_argument("--forzar", action="store_true", help="Volver a traducir aunque ya exista el resultado.")
    p.add_argument("--ignorar-cache", "--ignore-cache", dest="ignorar_cache", action="store_true",
                   help="No usar la caché de traducciones (gasta cuota de nuevo).")
    p.add_argument("--ocr", choices=["auto", "si", "no"], default="auto", help="OCR para PDF escaneados (por defecto: auto).")
    p.add_argument("--modelo", default=None, help="Modelo (por defecto: el de .env o ajustes).")
    p.add_argument("--razonamiento", choices=["low", "medium", "high", "xhigh"], default=None, help="thinking_level.")
    p.add_argument("--concurrencia", type=int, default=None, help="Peticiones simultáneas.")
    p.add_argument("--rpm", type=int, default=None, help="Máximo de peticiones por minuto (0 = sin límite).")
    p.add_argument("-v", "--detallado", action="store_true", help="Más mensajes en consola.")
    return p


def cli(args: argparse.Namespace) -> int:
    import logging

    from pylore import config, logs, system
    from pylore.engine.pipeline import Cancelado, ErrorTraduccion, OpcionesTraduccion, Progreso, motor
    from pylore.web.server import recoger_pdfs

    system.configurar_cache_modelos()
    logs.configurar_registro(system.ruta_log(), consola=True, detallado=args.detallado)
    logs.activar_volcado_fallos(system.ruta_log())
    log = logging.getLogger(__name__)

    ajustes = config.cargar_ajustes()
    if args.modelo:
        ajustes.modelo = args.modelo
    if args.razonamiento:
        ajustes.nivel_razonamiento = args.razonamiento
    if args.concurrencia:
        ajustes.concurrencia = args.concurrencia
    if args.rpm is not None:
        ajustes.peticiones_por_minuto = args.rpm
    ajustes.validar()

    pdfs = recoger_pdfs(args.rutas, args.recursivo)
    if not pdfs:
        log.error("No se han encontrado PDF en las rutas indicadas.")
        return 1
    opciones = OpcionesTraduccion(
        lang_in=args.origen,
        lang_out=args.destino,
        paginas=args.paginas,
        salida=args.salida,
        usar_glosario=not args.sin_glosario,
        ocr=args.ocr,
        forzar=args.forzar,
        ignorar_cache=args.ignorar_cache,
        glosario_personalizado=args.glosario,
    )
    log.info("Modelo: %s · razonamiento: %s · %d PDF en cola. Registro: %s",
             ajustes.modelo, ajustes.nivel_razonamiento, len(pdfs), system.ruta_log())

    ultimo = {"txt": ""}

    def progreso(p: Progreso) -> None:
        txt = f"  {p.porcentaje:5.1f} % · {p.etapa}" + (f" ({p.etapa_actual}/{p.etapa_total})" if p.etapa_total > 1 else "")
        if txt != ultimo["txt"]:
            ultimo["txt"] = txt
            print(txt, end="\r" if sys.stdout.isatty() else "\n", flush=True)

    fallos = 0
    for i, pdf in enumerate(pdfs, 1):
        log.info("[%d/%d] %s", i, len(pdfs), pdf)
        try:
            r = motor().traducir(pdf, opciones, ajustes, progreso)
        except Cancelado:
            log.warning("Cancelado.")
            return 130
        except ErrorTraduccion as exc:
            fallos += 1
            log.error("  ✖ %s", exc.mensaje_usuario)
            if "cuota" in exc.mensaje_usuario.lower() or "clave" in exc.mensaje_usuario.lower():
                break
            continue
        except KeyboardInterrupt:
            log.warning("Interrumpido. Vuelve a ejecutarlo para reanudar: lo ya traducido está en caché.")
            return 130
        print()
        if r.omitido:
            log.info("  Ya estaba traducido: %s", r.mono or r.bilingue)
        else:
            log.info("  ✔ %.1f s · %s", r.segundos, r.metricas)
            for ruta in (r.mono, r.bilingue):
                if ruta:
                    log.info("  → %s", ruta)
        v = r.verificacion
        if v:
            log.info("  Verificación: %s · páginas %d/%d · longitud %.0f %% · sin traducir %.1f %%",
                     v.estado.upper(), v.paginas_original, v.paginas_traducido, v.proporcion_global * 100, v.sin_traducir_global * 100)
            for m in v.sospechosas:
                log.warning("    Página %d: %s", m.pagina, " ".join(m.motivos))
    return 1 if fallos else 0


def main(argv: list[str] | None = None) -> int:
    args = crear_parser().parse_args(argv)
    if args.comprobar_ventana:
        from pylore.launcher import comprobar_ventana

        return comprobar_ventana()
    if args.web or not args.rutas:
        from pylore.launcher import main as iniciar_web

        return iniciar_web(abrir_navegador=not args.sin_navegador, ventana=not args.navegador)
    return cli(args)


