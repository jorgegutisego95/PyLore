"""Cola de trabajos (`jobs.py`): estados, persistencia, errores, cuota, reanudación y sustitución de
páginas. El motor es siempre falso: nada de red ni de BabelDOC."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pymupdf
import pytest

from pylore import config, jobs
from pylore.engine.pipeline import Cancelado, ErrorCuota, ErrorTraduccion, OpcionesTraduccion, Progreso, ResultadoTraduccion
from pylore.jobs import Estado, GestorTrabajos, Trabajo


@pytest.fixture
def gestor(carpeta_app, tmp_path):
    g = GestorTrabajos(tmp_path / "estado-cola")
    yield g
    g.detener()


class MotorFalso:
    """Motor que avisa del progreso indicado y luego devuelve un resultado o lanza un error."""

    def __init__(self, resultado=None, error: BaseException | None = None, progresos: list[Progreso] | None = None):
        self.resultado, self.error, self.progresos = resultado, error, progresos or []
        self.llamadas: list[dict] = []
        self.vistos: list[dict] = []  # estado del trabajo tras cada aviso

    def traducir(self, pdf, opciones, ajustes, al_progresar, parar, carpeta):
        self.llamadas.append({"pdf": pdf, "opciones": opciones, "carpeta": carpeta, "parar": parar})
        for p in self.progresos:
            al_progresar(p)
            self.vistos.append(dict(self.trabajo.publico())) if hasattr(self, "trabajo") else None
        if self.error is not None:
            raise self.error
        return self.resultado


def _resultado(pdf: Path, **kw) -> ResultadoTraduccion:
    r = ResultadoTraduccion(pdf_original=pdf, paginas_traducidas=kw.pop("paginas", 2))
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def _usar(monkeypatch, motor: MotorFalso) -> MotorFalso:
    monkeypatch.setattr(jobs, "motor", lambda: motor)
    return motor


# ─── Añadir, confirmar, cancelar ──────────────────────────────────────────────────────────────
def test_anadir_no_duplica_y_estima(gestor, fabrica_pdf):
    pdf = fabrica_pdf("libro.pdf", ["uno", "dos", "tres"])
    a = gestor.anadir(pdf, OpcionesTraduccion())
    assert gestor.anadir(pdf, OpcionesTraduccion()) is a  # el mismo PDF y páginas: no se repite
    b = gestor.anadir(pdf, OpcionesTraduccion(paginas="1"))
    assert b is not a and a.estado == Estado.EN_COLA and a.paginas_total == 3 and a.estimacion["peticiones"] >= 1
    assert [t["id"] for t in gestor.instantanea()["trabajos"]] == [a.id, b.id]
    assert json.loads(gestor.ruta_cola.read_text(encoding="utf-8"))["trabajos"][0]["id"] == a.id


def test_pdf_roto_se_anade_sin_estimacion(gestor, tmp_path):
    roto = tmp_path / "roto.pdf"
    roto.write_bytes(b"no es un PDF")
    t = gestor.anadir(roto, OpcionesTraduccion())
    assert t.estimacion == {} and t.estado == Estado.EN_COLA


def test_confirmar_solo_los_preparados(gestor, fabrica_pdf):
    a = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion(), confirmar=True)
    b = gestor.anadir(fabrica_pdf("b.pdf", ["y"]), OpcionesTraduccion(), confirmar=True)
    c = gestor.anadir(fabrica_pdf("c.pdf", ["z"]), OpcionesTraduccion())
    assert a.estado == b.estado == Estado.PREPARADO and not a.ya_traducido
    assert gestor.confirmar([b.id]) == 1 and (a.estado, b.estado) == (Estado.PREPARADO, Estado.EN_COLA)
    assert gestor.confirmar() == 1 and a.estado == Estado.EN_COLA and c.estado == Estado.EN_COLA
    assert gestor.confirmar() == 0


def test_confirmar_sobrescribiendo_borra_lo_anterior(gestor, fabrica_pdf, monkeypatch, tmp_path):
    pdf = fabrica_pdf("a.pdf", ["x"])
    viejo = tmp_path / "traducidos" / "a-es.pdf"
    viejo.parent.mkdir()
    viejo.write_bytes(b"%PDF viejo")
    monkeypatch.setattr(jobs, "ya_traducido", lambda pdf, op: True)
    monkeypatch.setattr(jobs, "salidas_existentes", lambda pdf, op: [viejo])
    t = gestor.anadir(pdf, OpcionesTraduccion(), confirmar=True)
    carpeta = gestor._carpeta_trabajo(t.id)
    (carpeta / "chunk0000-mono.pdf").write_bytes(b"x")
    assert t.ya_traducido
    gestor.confirmar(sobrescribir=True)
    assert not viejo.exists() and not carpeta.exists()
    assert t.opciones["forzar"] and t.opciones["ignorar_cache"] and not t.ya_traducido


def test_cancelar(gestor, fabrica_pdf):
    t = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    assert gestor.cancelar(t.id) and t.estado == Estado.CANCELADO
    assert gestor.historial()[0]["id"] == t.id and gestor.historial()[0]["estado"] == "cancelado"
    assert not gestor.cancelar(t.id) and not gestor.cancelar("no-existe")
    # Traduciendo: se pide parar al motor; el estado final lo pone el propio trabajo al salir.
    u = gestor.anadir(fabrica_pdf("b.pdf", ["y"]), OpcionesTraduccion())
    u.estado = Estado.TRADUCIENDO
    assert gestor.cancelar(u.id) and u.etapa == "Cancelando…" and gestor._cancelaciones[u.id].is_set()
    assert u.estado == Estado.TRADUCIENDO


def test_mover_pausar_y_quitar(gestor, fabrica_pdf):
    ids = [gestor.anadir(fabrica_pdf(f"{n}.pdf", [n]), OpcionesTraduccion()).id for n in "abc"]
    assert gestor.mover(ids[2], -5) and gestor._orden == [ids[2], ids[0], ids[1]]
    assert gestor.mover(ids[2], 99) and gestor._orden == [ids[0], ids[1], ids[2]]
    assert not gestor.mover("no-existe", 1)
    gestor.pausar(True)
    assert json.loads(gestor.ruta_cola.read_text(encoding="utf-8"))["pausada"] is True
    assert not gestor.quitar(ids[0])  # en cola: no se quita
    gestor.cancelar(ids[0])
    assert gestor.quitar(ids[0]) and ids[0] not in gestor._orden
    assert gestor.historial()[0]["id"] == ids[0]  # sigue en el historial


def test_borrar_historial_respeta_lo_visible(gestor, fabrica_pdf):
    a = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    b = gestor.anadir(fabrica_pdf("b.pdf", ["y"]), OpcionesTraduccion())
    for t in (a, b):
        gestor._carpeta_trabajo(t.id)
        gestor.cancelar(t.id)
    gestor.quitar(a.id)
    gestor.borrar_historial()
    assert gestor.historial() == []
    assert not (gestor.carpeta / "jobs" / a.id).exists()  # ya no se ve: se borra su carpeta
    assert (gestor.carpeta / "jobs" / b.id).exists()  # aún se ve en la lista: se conserva


# ─── Persistencia: cerrar y volver a abrir ────────────────────────────────────────────────────
def test_al_abrir_lo_pendiente_espera_al_boton(gestor, fabrica_pdf, tmp_path, monkeypatch):
    """Al abrir PyLore nada se traduce solo (ni gasta cuota): lo que quedó a medias, en cola o esperando
    cuota aparece en pausa y sigue donde se quedó al pulsar «▶ Seguir»."""
    a = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion(paginas="1"))
    b = gestor.anadir(fabrica_pdf("b.pdf", ["y"]), OpcionesTraduccion())
    c = gestor.anadir(fabrica_pdf("c.pdf", ["z"]), OpcionesTraduccion())
    d = gestor.anadir(fabrica_pdf("d.pdf", ["w"]), OpcionesTraduccion())
    a.estado, a.porcentaje = Estado.TRADUCIENDO, 40.0  # el programa se cerró a medias
    b.estado, b.reanudar_en = Estado.ESPERANDO_CUOTA, time.time() + 600
    gestor.cancelar(c.id)
    gestor.pausar(False)
    motor = _usar(monkeypatch, MotorFalso(_resultado(Path(a.pdf))))
    nuevo = GestorTrabajos(tmp_path / "estado-cola")
    assert nuevo._orden == [a.id, b.id, d.id]
    for i in (a.id, b.id, d.id):
        t = nuevo.obtener(i)
        assert t.estado == Estado.PREPARADO and t.interrumpido and t.publico()["interrumpido"]
    assert nuevo.obtener(a.id).porcentaje == 40.0 and nuevo.obtener(a.id).opciones["paginas"] == "1"
    nuevo.iniciar()
    time.sleep(0.4)
    assert motor.llamadas == []  # nada se reanuda solo
    assert nuevo.confirmar([a.id]) == 1 and not nuevo.obtener(a.id).interrumpido
    fin = time.time() + 5
    while nuevo.obtener(a.id).estado != Estado.TERMINADO and time.time() < fin:
        time.sleep(0.05)
    assert [Path(x["pdf"]).name for x in motor.llamadas] == ["a.pdf"]
    assert motor.llamadas[0]["carpeta"] == nuevo.carpeta / "jobs" / a.id  # la misma carpeta: sigue donde iba
    nuevo.detener()


def test_cerrar_pylore_no_cancela_lo_que_se_traduce(gestor, fabrica_pdf, tmp_path, monkeypatch):
    """Al cerrar (o actualizar) con una traducción en marcha, el motor se para, pero el trabajo no pasa
    al historial como «cancelado»: sigue en la lista y al volver a abrir espera a «▶ Seguir»."""
    empezado = threading.Event()

    class Motor:
        def traducir(self, pdf, opciones, ajustes, al_progresar, parar, carpeta):
            empezado.set()
            parar.wait(5)
            raise Cancelado()

    monkeypatch.setattr(jobs, "motor", lambda: Motor())
    t = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    hilo = threading.Thread(target=gestor._procesar, args=(t,))
    hilo.start()
    assert empezado.wait(5)
    gestor.detener()
    hilo.join(5)
    assert t.estado != Estado.CANCELADO and gestor.historial() == []
    nuevo = GestorTrabajos(tmp_path / "estado-cola")
    assert nuevo._orden == [t.id] and nuevo.obtener(t.id).estado == Estado.PREPARADO and nuevo.obtener(t.id).interrumpido


@pytest.mark.parametrize("contenido", ["{roto", "[]", '{"trabajos": []}'])
def test_cola_ilegible_o_vacia(tmp_path, carpeta_app, contenido):
    carpeta = tmp_path / "d"
    carpeta.mkdir()
    (carpeta / "queue.json").write_text(contenido, encoding="utf-8")
    assert GestorTrabajos(carpeta)._orden == []


def test_cola_en_formato_antiguo(tmp_path, carpeta_app):
    carpeta = tmp_path / "d"
    carpeta.mkdir()
    t = Trabajo(id="abc123", pdf="/x.pdf", nombre="x.pdf", opciones={})
    (carpeta / "queue.json").write_text(json.dumps([t.publico()]), encoding="utf-8")
    g = GestorTrabajos(carpeta)
    assert g._orden == ["abc123"] and not g.pausada


def test_trabajo_de_una_version_futura_se_carga(tmp_path, carpeta_app):
    """Campos que esta versión no conoce (de una versión más nueva) se ignoran en vez de romper la cola."""
    carpeta = tmp_path / "d"
    carpeta.mkdir()
    datos = Trabajo(id="abc", pdf="/x.pdf", nombre="x", opciones={}).publico() | {"campo_nuevo": 1}
    (carpeta / "queue.json").write_text(json.dumps({"trabajos": [datos]}), encoding="utf-8")
    assert GestorTrabajos(carpeta).obtener("abc").nombre == "x"


# ─── Procesar: éxito, avisos y mensajes ───────────────────────────────────────────────────────
def test_procesar_con_exito(gestor, fabrica_pdf, monkeypatch, tmp_path):
    pdf = fabrica_pdf("a.pdf", ["x", "y"])
    mono = fabrica_pdf("a-es.pdf", ["X", "Y"])
    res = _resultado(pdf, mono=mono, bilingue=None, metricas={"peticiones": 3, "modelo_final": "m2"},
                     cambios_de_modelo=["«m1» agotó; se sigue con «m2».", "«m1» agotó; se sigue con «m2»."],
                     terminos=[{"original": "Shifting Tower", "traduccion": "Torre Cambiante"}])
    motor = _usar(monkeypatch, MotorFalso(res))
    t = gestor.anadir(pdf, OpcionesTraduccion(lang_out="fr"))
    t.metricas = {"peticiones": 5, "modelo_final": "m1"}  # de una ejecución anterior (reanudación)
    terminados = []
    gestor.al_terminar.append(terminados.append)
    gestor.al_terminar.append(lambda t: 1 / 0)  # un aviso que falla no rompe nada
    gestor._procesar(t)
    assert t.estado == Estado.TERMINADO and t.porcentaje == 100 and t.mono == str(mono) and t.bilingue is None
    assert t.metricas == {"peticiones": 8, "modelo_final": "m2"}
    assert t.avisos == ["«m1» agotó; se sigue con «m2»."]
    assert "1 término" in t.mensaje and t.terminos[0]["traduccion"] == "Torre Cambiante"
    assert terminados == [t] and gestor.historial()[0]["estado"] == "terminado"
    assert motor.llamadas[0]["opciones"].lang_out == "fr" and motor.llamadas[0]["carpeta"] == gestor.carpeta / "jobs" / t.id
    assert json.loads(gestor.ruta_cola.read_text(encoding="utf-8"))["trabajos"] == []  # ya no está pendiente


def test_mensaje_segun_la_verificacion(gestor, fabrica_pdf, monkeypatch):
    class Verificacion:
        def __init__(self, estado, sospechosas):
            self.estado, self.sospechosas = estado, sospechosas

        def como_dict(self):
            return {"estado": self.estado}

    pdf = fabrica_pdf("a.pdf", ["x"])
    for verif, esperado in ((Verificacion("ok", []), "Traducción completa y verificada."),
                            (Verificacion("revisar", [3, 7]), "Revisa 2 página(s)"),
                            (Verificacion("revisar", []), "Traducido con avisos.")):
        _usar(monkeypatch, MotorFalso(_resultado(pdf, verificacion=verif)))
        t = gestor.anadir(pdf, OpcionesTraduccion(paginas=str(id(verif))))
        gestor._procesar(t)
        assert esperado in t.mensaje and t.verificacion == {"estado": verif.estado}
    _usar(monkeypatch, MotorFalso(_resultado(pdf, omitido=True)))
    t = gestor.anadir(pdf, OpcionesTraduccion(paginas="9"))
    gestor._procesar(t)
    assert t.omitido and "reutiliza" in t.mensaje


def test_progreso(gestor, fabrica_pdf, monkeypatch):
    """El porcentaje no retrocede, el aviso de una etapa se borra en la siguiente, los tramos y el
    modelo se anotan, y la etapa «Verificando» cambia el estado."""
    pdf = fabrica_pdf("a.pdf", ["x"])
    progresos = [
        Progreso("Preparando el motor", 1, mensaje="La primera vez descarga ~300 MB de modelos."),
        Progreso("Preparando el motor", 2),
        Progreso("Traduciendo", 40, tramo=1, tramos=2, paginas_hechas=[1], paginas_total=2, modelo="Gemini · m",
                 parcial="/p.pdf", cambio_modelo="cambio", metricas={"peticiones": 2}),
        Progreso("Traduciendo", 30),
        Progreso("Verificando", 99),
    ]
    motor = _usar(monkeypatch, MotorFalso(_resultado(pdf), progresos=progresos))
    t = gestor.anadir(pdf, OpcionesTraduccion())
    motor.trabajo = t
    gestor._procesar(t)
    vistos = motor.vistos
    assert vistos[0]["mensaje"].startswith("La primera vez") and vistos[1]["mensaje"].startswith("La primera vez")
    assert vistos[2]["mensaje"] == "" and vistos[2]["tramos"] == 2 and vistos[2]["modelo"] == "Gemini · m"
    assert vistos[2]["paginas_hechas"] == [1] and vistos[2]["parcial"] == "/p.pdf" and vistos[2]["metricas"] == {"peticiones": 2}
    assert vistos[3]["porcentaje"] == 40  # no retrocede
    assert vistos[4]["estado"] == "verificando"
    assert t.avisos == ["cambio"] and t.parcial is None and t.estado == Estado.TERMINADO


def test_el_progreso_tras_cancelar_se_ignora(gestor, fabrica_pdf, monkeypatch):
    pdf = fabrica_pdf("a.pdf", ["x"])

    class Motor:
        def traducir(self, pdf, opciones, ajustes, al_progresar, parar, carpeta):
            parar.set()
            al_progresar(Progreso("Traduciendo", 80))
            raise Cancelado()

    monkeypatch.setattr(jobs, "motor", lambda: Motor())
    t = gestor.anadir(pdf, OpcionesTraduccion())
    gestor._procesar(t)
    assert t.estado == Estado.CANCELADO and t.porcentaje < 80 and "conserva" in t.mensaje


# ─── Errores y cuota ──────────────────────────────────────────────────────────────────────────
def _con_ajuste(monkeypatch, **valores):
    ajustes = config.Ajustes(**valores)
    monkeypatch.setattr(config, "cargar_ajustes", lambda: ajustes)


def test_error_de_traduccion_y_error_inesperado(gestor, fabrica_pdf, monkeypatch, caplog):
    pdf = fabrica_pdf("a.pdf", ["x"])
    _usar(monkeypatch, MotorFalso(error=ErrorTraduccion("El PDF está protegido.")))
    t = gestor.anadir(pdf, OpcionesTraduccion())
    gestor._procesar(t)
    assert t.estado == Estado.ERROR and t.mensaje == "El PDF está protegido."
    _usar(monkeypatch, MotorFalso(error=KeyError("detalle interno")))
    u = gestor.anadir(pdf, OpcionesTraduccion(paginas="1"))
    gestor._procesar(u)
    assert u.estado == Estado.ERROR and "registro" in u.mensaje and "detalle interno" not in u.mensaje
    assert "detalle interno" in caplog.text  # el detalle va al registro, no a la pantalla


def test_cuota_agotada_espera_y_se_reanuda(gestor, fabrica_pdf, monkeypatch):
    _con_ajuste(monkeypatch, al_agotar_cuota="esperar")
    pdf = fabrica_pdf("a.pdf", ["x"])
    _usar(monkeypatch, MotorFalso(error=ErrorCuota("Sin cuota.", espera=120)))
    t = gestor.anadir(pdf, OpcionesTraduccion())
    antes = time.time()
    gestor._procesar(t)
    assert t.estado == Estado.ESPERANDO_CUOTA and antes + 170 <= t.reanudar_en <= time.time() + 181
    assert "Reanudar ahora" in t.mensaje and "agotada_en" in t.cuota
    # Aún no toca: el trabajador no lo coge; «Reanudar ahora» sí.
    assert not gestor.reanudar_ahora("no-existe")
    assert gestor.reanudar_ahora(t.id) and t.reanudar_en <= time.time() and t.auto_reanudar
    assert gestor._siguiente() is t


def test_sin_auto_reanudar_no_sigue_solo(gestor, fabrica_pdf):
    t = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    t.estado, t.reanudar_en = Estado.ESPERANDO_CUOTA, time.time() - 1
    assert gestor.fijar_auto_reanudar(t.id, False) and not gestor.fijar_auto_reanudar("no", True)
    hilo = threading.Thread(target=lambda: setattr(t, "_cogido", gestor._siguiente()))
    hilo.start()
    time.sleep(0.3)
    gestor.detener()
    hilo.join(3)
    assert getattr(t, "_cogido", None) is None


@pytest.mark.parametrize(("ajuste", "permanente", "estado"), [
    ("detener", False, Estado.ERROR),
    ("esperar", True, Estado.ERROR),  # cuota que no se renueva (p. ej. sin saldo): no tiene sentido esperar
])
def test_cuota_que_termina_en_error(gestor, fabrica_pdf, monkeypatch, ajuste, permanente, estado):
    _con_ajuste(monkeypatch, al_agotar_cuota=ajuste)
    _usar(monkeypatch, MotorFalso(error=ErrorCuota("Sin saldo.", permanente=permanente)))
    t = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    gestor._procesar(t)
    assert t.estado == estado and t.mensaje == "Sin saldo."


def test_saturacion_siempre_espera(gestor, fabrica_pdf, monkeypatch):
    _con_ajuste(monkeypatch, al_agotar_cuota="detener")
    error = ErrorCuota("Servicio saturado.", espera=None)
    error.saturado = True
    _usar(monkeypatch, MotorFalso(error=error))
    t = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    gestor._procesar(t)
    assert t.estado == Estado.ESPERANDO_CUOTA and t.cuota["saturado"] and t.reanudar_en >= time.time() + 800


def test_reintentar(gestor, fabrica_pdf, monkeypatch):
    _usar(monkeypatch, MotorFalso(error=ErrorTraduccion("falló")))
    t = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    gestor._procesar(t)
    assert gestor.reintentar(t.id) is t and t.estado == Estado.EN_COLA and t.mensaje == "" and t.porcentaje == 0
    assert gestor.reintentar(t.id) is t  # ya en cola: no cambia nada
    assert gestor.reintentar("no-existe") is None
    # Desde el historial (ya quitado de la lista).
    gestor.cancelar(t.id)
    gestor.quitar(t.id)
    assert gestor.obtener(t.id) is None
    vuelto = gestor.reintentar(t.id)
    assert vuelto.id == t.id and vuelto.estado == Estado.EN_COLA and gestor._orden[-1] == t.id


def test_tiempo_activo_sin_esperas(gestor, fabrica_pdf, monkeypatch):
    pdf = fabrica_pdf("a.pdf", ["x"])

    class Lento:
        def traducir(self, *a, **k):
            time.sleep(0.2)
            return _resultado(pdf)

    monkeypatch.setattr(jobs, "motor", lambda: Lento())
    t = gestor.anadir(pdf, OpcionesTraduccion())
    t.segundos_activos = 10.0
    gestor._procesar(t)
    assert 10.15 <= t.segundos_activos < 11 and t.inicio_ejecucion is None


# ─── Trabajador en segundo plano ──────────────────────────────────────────────────────────────
def test_el_trabajador_procesa_en_orden_y_respeta_la_pausa(gestor, fabrica_pdf, monkeypatch):
    orden = []

    class Motor:
        def traducir(self, pdf, *a, **k):
            orden.append(Path(pdf).name)
            return _resultado(Path(pdf))

    monkeypatch.setattr(jobs, "motor", lambda: Motor())
    gestor.pausar(True)
    a = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    b = gestor.anadir(fabrica_pdf("b.pdf", ["y"]), OpcionesTraduccion())
    p = gestor.anadir(fabrica_pdf("p.pdf", ["z"]), OpcionesTraduccion(), confirmar=True)  # sin confirmar: no se toca
    gestor.mover(b.id, -1)
    gestor.iniciar()
    gestor.iniciar()  # idempotente
    time.sleep(0.4)
    assert orden == [] and gestor.ocupado()
    gestor.pausar(False)
    fin = time.time() + 5
    while gestor.ocupado() and time.time() < fin:
        time.sleep(0.05)
    assert orden == ["b.pdf", "a.pdf"] and a.estado == b.estado == Estado.TERMINADO and p.estado == Estado.PREPARADO
    v = gestor.version
    assert gestor.esperar_cambio(v, 0.3) == v  # sin cambios: vence el plazo


def test_detener_corta_la_espera(gestor):
    inicio = time.time()
    hilo = threading.Thread(target=gestor.esperar_cambio, args=(gestor.version, 30))
    hilo.start()
    gestor.detener()
    hilo.join(2)
    assert not hilo.is_alive() and time.time() - inicio < 2 and gestor.detenido


# ─── Retraducir una página y sustituirla ──────────────────────────────────────────────────────
def _pdf_paginas(ruta: Path, textos: list[str], ancho: float = 300) -> Path:
    doc = pymupdf.open()
    for x in textos:
        doc.new_page(width=ancho, height=400).insert_text((20, 40), x)
    doc.save(ruta)
    return ruta


def _terminado(gestor, pdf: Path, mono: Path | None, bilingue: Path | None, opciones: dict | None = None) -> Trabajo:
    t = gestor.anadir(pdf, OpcionesTraduccion(**(opciones or {})))
    gestor.cancelar(t.id)
    t.estado, t.mono, t.bilingue = Estado.TERMINADO, str(mono) if mono else None, str(bilingue) if bilingue else None
    gestor._al_historial(t)
    return t


def test_retraducir_pagina_valida(gestor, fabrica_pdf, tmp_path):
    pdf = fabrica_pdf("a.pdf", ["1", "2", "3"])
    sin = _terminado(gestor, pdf, None, None)
    with pytest.raises(ValueError):
        gestor.retraducir_pagina(sin.id, 1)
    t = _terminado(gestor, pdf, fabrica_pdf("a-es.pdf", ["1", "2", "3"]), None, {"paginas": "2-3"})
    with pytest.raises(ValueError):
        gestor.retraducir_pagina(t.id, 1)  # no forma parte de la traducción
    with pytest.raises(ValueError):
        gestor.retraducir_pagina(t.id, 2, {"proveedor": "gemini", "modelo": "x", "nivel": "infinito"})
    r = gestor.retraducir_pagina(t.id, 3, {"proveedor": "openai", "modelo": " gpt-x ", "nivel": "high"})
    assert r.opciones["paginas"] == "3" and r.opciones["modelo_preferido"] == {"proveedor": "openai", "modelo": "gpt-x", "nivel": "high"}
    assert r.sustituye == {"trabajo": t.id, "pagina": 3}
    assert r.opciones["fragmento"] is None and r.opciones["indicaciones"] is None


def test_retraducir_lo_seleccionado_con_indicaciones(gestor, fabrica_pdf):
    """«Retraducir lo seleccionado»: el texto marcado y las indicaciones del usuario viajan en las opciones."""
    pdf = fabrica_pdf("b.pdf", ["1", "2"])
    t = _terminado(gestor, pdf, fabrica_pdf("b-es.pdf", ["1", "2"]), None)
    r = gestor.retraducir_pagina(t.id, 2, fragmento="  la  tabla\nmal  " + "x" * 3000, indicaciones=" La tabla no se ve bien ")
    assert r.opciones["fragmento"].startswith("la tabla mal x") and len(r.opciones["fragmento"]) == 1500
    assert r.opciones["indicaciones"] == "La tabla no se ve bien"
    r = gestor.retraducir_pagina(t.id, 1, fragmento="Introducción ............ 4 Premisa ..... 5")
    assert r.opciones["fragmento"] == "Introducción … 4 Premisa … 5"


@pytest.mark.parametrize("diseno", ["lado_a_lado", "alterno"])
def test_sustituir_pagina_en_el_bilingue(gestor, fabrica_pdf, tmp_path, diseno):
    """La página retraducida entra en el traducido (documento entero) y en el bilingüe (solo las
    páginas traducidas): una página doble, o dos seguidas si es en páginas alternas."""
    pdf = _pdf_paginas(tmp_path / "a.pdf", ["o1", "o2", "o3"])
    mono = _pdf_paginas(tmp_path / "a-es.pdf", ["t1", "t2 mal", "t3"])
    if diseno == "alterno":
        bilingue = _pdf_paginas(tmp_path / "a-bil.pdf", ["o2", "t2 mal", "o3", "t3"])
        pieza_bil = _pdf_paginas(tmp_path / "p-bil.pdf", ["o2", "t2 bien"])
    else:
        bilingue = _pdf_paginas(tmp_path / "a-bil.pdf", ["o2|t2 mal", "o3|t3"], ancho=600)
        pieza_bil = _pdf_paginas(tmp_path / "p-bil.pdf", ["o2|t2 bien"], ancho=600)
    t = _terminado(gestor, pdf, mono, bilingue, {"paginas": "2-3"})
    r = gestor.retraducir_pagina(t.id, 2)
    pieza = _pdf_paginas(tmp_path / "p.pdf", ["t1", "t2 bien", "t3"])
    r.mono, r.bilingue = str(pieza), str(pieza_bil)
    mensaje = gestor._sustituir_pagina(r)
    assert "sustituida" in mensaje
    with pymupdf.open(mono) as d:
        assert [p.get_text().strip() for p in d] == ["t1", "t2 bien", "t3"]
    with pymupdf.open(bilingue) as d:
        textos = [p.get_text().strip() for p in d]
    assert textos == (["o2", "t2 bien", "o3", "t3"] if diseno == "alterno" else ["o2|t2 bien", "o3|t3"])
    assert not pieza.exists() and not pieza_bil.exists() and r.mono == str(mono) and r.bilingue == str(bilingue)


def test_sustituir_sin_poder_deja_la_pieza_aparte(gestor, fabrica_pdf, tmp_path):
    pdf = _pdf_paginas(tmp_path / "a.pdf", ["o1", "o2"])
    mono = _pdf_paginas(tmp_path / "a-es.pdf", ["t1"])  # un número de páginas que no cuadra
    t = _terminado(gestor, pdf, mono, None)
    r = gestor.retraducir_pagina(t.id, 1)
    r.mono = str(_pdf_paginas(tmp_path / "p.pdf", ["t1 bien"]))
    r.sustituye = {"trabajo": t.id, "pagina": 2}
    assert "aparte" in gestor._sustituir_pagina(r) and Path(r.mono).exists()
    r.sustituye = {"trabajo": "no-existe", "pagina": 1}
    assert gestor._sustituir_pagina(r) is None


# ─── Piezas sueltas ───────────────────────────────────────────────────────────────────────────
def test_estimador_de_tiempo(monkeypatch):
    reloj = [1000.0]
    monkeypatch.setattr(jobs.time, "monotonic", lambda: reloj[0])
    e = jobs.EstimadorTiempo()
    assert e.actualizar(1) is None  # arranque
    reloj[0] += 10
    assert e.actualizar(4) is None  # aún menos del 5 %
    reloj[0] += 10
    assert e.actualizar(21) == pytest.approx((100 - 21) / 1.0)  # 20 puntos en 20 s
    reloj[0] += 400  # las muestras de hace más de 5 minutos se olvidan
    assert e.actualizar(21) is None


def test_sumar_metricas_y_opciones():
    assert jobs.sumar_metricas({"a": 1, "m": "x"}, {"a": 2, "b": 3, "m": "y"}) == {"a": 3, "b": 3, "m": "y"}
    assert jobs.sumar_metricas({"a": 1}, None) == {"a": 1}
    o = jobs.opciones_desde_dict({"lang_out": "de", "glosario_personalizado": "/g.csv", "desconocida": 1})
    assert o.lang_out == "de" and o.glosario_personalizado == Path("/g.csv")
    assert jobs.opciones_desde_dict(jobs.opciones_a_dict(o)) == o


@pytest.mark.parametrize("modelo", [None, [], {"proveedor": "gemini"}, {"proveedor": "x", "modelo": "m"},
                                    {"proveedor": "gemini", "modelo": "m" * 121}, {"proveedor": "gemini", "modelo": "m\tx"}])
def test_modelo_no_valido(modelo):
    with pytest.raises(ValueError):
        jobs._modelo_valido(modelo)


def test_sustituir_muchas_veces_no_engorda_el_pdf(gestor, tmp_path):
    """Retraducir páginas una y otra vez no debe multiplicar el tamaño (antes cada página nueva traía su
    propia copia de las imágenes y fuentes: un PDF de 30 MB acababa en 300)."""
    imagen = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 400), False)
    for x in range(0, 400, 7):
        imagen.set_rect(pymupdf.IRect(x, 0, x + 3, 400), (x % 255, 90, 200))

    def con_imagen(ruta, textos):
        doc = pymupdf.open()
        for x in textos:
            p = doc.new_page(width=300, height=400)
            p.insert_image(p.rect, pixmap=imagen)
            p.insert_text((20, 40), x)
        doc.save(ruta, garbage=4, deflate=True)
        return ruta

    pdf = con_imagen(tmp_path / "a.pdf", ["o1", "o2", "o3"])
    mono = con_imagen(tmp_path / "a-es.pdf", ["t1", "t2", "t3"])
    t = _terminado(gestor, pdf, mono, None)
    inicial = mono.stat().st_size
    for k in range(8):
        r = gestor.retraducir_pagina(t.id, 2)
        r.mono = str(con_imagen(tmp_path / f"p{k}.pdf", ["t1", f"t2 v{k}", "t3"]))
        assert "sustituida" in gestor._sustituir_pagina(r)
    assert mono.stat().st_size < inicial * 1.3
    with pymupdf.open(mono) as d:
        assert d[1].get_text().strip() == "t2 v7"


def test_pendiente_de_confirmar_no_arranca_solo_tras_un_cierre(gestor, fabrica_pdf, tmp_path):
    """Al volver a abrir PyLore, lo que esperaba confirmación sigue esperando: no gasta cuota sin permiso."""
    t = gestor.anadir(fabrica_pdf("p.pdf", ["x"]), OpcionesTraduccion(), confirmar=True)
    gestor.pausar(False)
    nuevo = GestorTrabajos(tmp_path / "estado-cola")
    assert nuevo.obtener(t.id).estado == Estado.PREPARADO
    assert nuevo.confirmar([t.id]) == 1 and nuevo.obtener(t.id).estado == Estado.EN_COLA


def test_al_anadir_se_avisan_las_fuentes_incompletas(gestor, fabrica_pdf, monkeypatch):
    """Sin gastar cuota, al añadir el PDF se buscan las fuentes a las que les faltan letras del destino."""
    from pylore.engine import fonts

    analisis = [fonts.Eleccion("marcellus", "Marcellus-Regular", 100, "parecida"),
                fonts.Eleccion("myriad", "MyriadPro-Regular", 50, "instalada", completa=True)]
    monkeypatch.setattr(fonts, "analizar", lambda pdf, paginas, lang: analisis)
    t = gestor.anadir(fabrica_pdf("f.pdf", ["x"]), OpcionesTraduccion(), confirmar=True)
    for _ in range(100):
        if t.fuentes_incompletas is not None:
            break
        time.sleep(0.05)
    assert t.fuentes_incompletas == [{"clave": "marcellus", "nombre": "Marcellus"}]


def test_dos_revisiones_de_la_misma_pagina_no_se_juntan(gestor, fabrica_pdf):
    """Una retraducción con indicaciones no se descarta aunque ya haya otra de esa página en la cola."""
    pdf = fabrica_pdf("c.pdf", ["1", "2"])
    t = _terminado(gestor, pdf, fabrica_pdf("c-es.pdf", ["1", "2"]), None)
    a = gestor.retraducir_pagina(t.id, 2)
    b = gestor.retraducir_pagina(t.id, 2, indicaciones="La tabla no se ve bien")
    assert a.id != b.id and b.opciones["indicaciones"] == "La tabla no se ve bien"


def test_elegir_otra_fuente_no_tira_los_tramos_traducidos(tmp_path):
    """Las fuentes solo cambian cómo se escribe: al cambiarlas se rehace el plan de fuentes, pero los
    tramos ya traducidos (y pagados) se conservan. Otras opciones sí obligan a rehacerlos."""
    from pylore.engine.pipeline import comprobar_firma

    comprobar_firma(tmp_path, "firma", {})
    (tmp_path / "chunk_0_mono.pdf").write_bytes(b"x")
    (tmp_path / "fonts_plan.json").write_text("{}")
    comprobar_firma(tmp_path, "firma", {"marcellus": "sistema:ubuntu"})
    assert (tmp_path / "chunk_0_mono.pdf").exists() and not (tmp_path / "fonts_plan.json").exists()
    (tmp_path / "fonts_plan.json").write_text("{}")
    comprobar_firma(tmp_path, "firma", {"marcellus": "sistema:ubuntu"})
    assert (tmp_path / "fonts_plan.json").exists()  # sin cambios: se reutiliza
    comprobar_firma(tmp_path, "otra", {"marcellus": "sistema:ubuntu"})
    assert not (tmp_path / "chunk_0_mono.pdf").exists()


def test_el_aviso_de_espera_se_pone_y_se_quita_sin_cambiar_de_etapa(gestor, fabrica_pdf, monkeypatch):
    pdf = fabrica_pdf("a.pdf", ["x"])
    progresos = [Progreso("Traduciendo las tablas", 40), Progreso("Traduciendo las tablas", 40, espera="Se reintenta en 5 s."),
                 Progreso("Traduciendo las tablas", 40), Progreso("Traduciendo las tablas", 40, espera="")]
    motor = _usar(monkeypatch, MotorFalso(_resultado(pdf), progresos=progresos))
    t = gestor.anadir(pdf, OpcionesTraduccion())
    motor.trabajo = t
    gestor._procesar(t)
    assert [v["mensaje"] for v in motor.vistos] == ["", "Se reintenta en 5 s.", "Se reintenta en 5 s.", ""]


def test_cambiar_de_modelo_solo_mientras_traduce_y_marca_desde_cuando_no_contesta(gestor, fabrica_pdf, monkeypatch):
    """El botón «Cambiar al modelo de respaldo» usa la función que el motor entrega al crear el traductor; la
    tarjeta sabe desde cuándo el modelo no contesta (`espera_desde`) y lo olvida cuando vuelve a contestar."""
    t = gestor.anadir(fabrica_pdf("a.pdf", ["x"]), OpcionesTraduccion())
    with pytest.raises(ValueError, match="no está traduciendo"):
        gestor.cambiar_modelo(t.id)  # aún sin empezar
    dentro, soltar, cambios = threading.Event(), threading.Event(), []

    class Motor:
        def traducir(self, pdf, opciones, ajustes, al_progresar, parar, carpeta):
            al_progresar(Progreso("Traduciendo", 10, cambiar_modelo=lambda: cambios.append("cambiado") or "aviso"))
            al_progresar(Progreso("Traduciendo", 10, espera="El servicio no responde"))
            dentro.set()
            soltar.wait(5)
            al_progresar(Progreso("Traduciendo", 20, espera=""))
            return _resultado(pdf)

    monkeypatch.setattr(jobs, "motor", lambda: Motor())
    hilo = threading.Thread(target=gestor._procesar, args=(t,))
    hilo.start()
    assert dentro.wait(5)
    assert t.espera_desde is not None and gestor.cambiar_modelo(t.id) == "aviso" and cambios == ["cambiado"]
    soltar.set()
    hilo.join(5)
    assert t.espera_desde is None and t.estado == Estado.TERMINADO
    with pytest.raises(ValueError, match="no está traduciendo"):
        gestor.cambiar_modelo(t.id)
