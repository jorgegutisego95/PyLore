import threading
import time

import pytest

from pylore.motor.traductor_llm import ErrorSaturacion, Freno, LimitadorRPM, TraduccionCancelada, TraductorRolLLM
from pylore.proveedores import ClienteLLM, ErrorCuotaAgotada, ErrorLimiteTemporal, RespuestaLLM
from pylore.proveedores.base import ErrorServicio

SATURADO = "503 UNAVAILABLE This model is currently experiencing high demand."


class ClienteFalso(ClienteLLM):
    def __init__(self, respuestas):
        self.modelo = "falso"
        self.respuestas = list(respuestas)
        self.llamadas = []

    def generar(self, prompt, sistema=None, formato_json=False):
        self.llamadas.append((prompt, sistema, formato_json))
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return RespuestaLLM(r, 10, 5, 3)


@pytest.fixture(autouse=True)
def sin_esperas(monkeypatch):
    monkeypatch.setattr(TraductorRolLLM, "ESPERA_MAXIMA", 0.01)
    monkeypatch.setattr(Freno, "PASOS", (0.01, 0.02, 0.03))


def _traductor(respuestas, **kw):
    return TraductorRolLLM(ClienteFalso(respuestas), "SISTEMA", "en", ignore_cache=True, **kw)


def test_sonda_llm_de_babeldoc():
    assert _traductor([]).do_llm_translate(None) is None


def test_reintenta_limites_temporales_y_cuenta_metricas():
    t = _traductor([ErrorLimiteTemporal("rpm", 0.001), ErrorLimiteTemporal("rpm", 0.001), "hola"])
    assert t.do_llm_translate("prompt", {"request_json_mode": True}) == "hola"
    m = t.metricas.como_dict()
    assert (m["llamadas_api"], m["llamadas_ok"], m["reintentos"], m["errores"]) == (3, 1, 2, 2)
    assert t.cliente.llamadas[-1][2] is True  # modo JSON pedido por BabelDOC
    assert t.token_count.value == 18


def test_cuota_agotada_detiene_sin_mas_llamadas():
    t = _traductor([ErrorCuotaAgotada("dia"), "no debería usarse"])
    with pytest.raises(ErrorCuotaAgotada):
        t.do_llm_translate("a")
    with pytest.raises(TraduccionCancelada):
        t.do_llm_translate("b")
    assert len(t.cliente.llamadas) == 1
    assert isinstance(t.error_fatal, ErrorCuotaAgotada)


def test_ruta_simple_usa_prompt_de_sistema():
    t = _traductor(["traducido"])
    assert t.do_translate("texto") == "traducido"
    assert t.cliente.llamadas[0][1] == "SISTEMA"


def test_cancelacion_interrumpe_la_espera():
    parar = threading.Event()
    parar.set()
    t = _traductor(["x"], parar=parar)
    with pytest.raises(TraduccionCancelada):
        t.do_llm_translate("a")


def test_marcadores_compatibles_con_babeldoc():
    t = _traductor([])
    assert t.get_formular_placeholder(3)[0] == "{v3}"
    assert t.get_rich_text_left_placeholder(2)[0] == "<style id='2'>"


def test_limitador_rpm():
    lim = LimitadorRPM(2)
    parar = threading.Event()
    t0 = time.monotonic()
    lim.esperar_turno(parar)
    lim.esperar_turno(parar)
    assert time.monotonic() - t0 < 0.5
    hilo = threading.Thread(target=lambda: (time.sleep(0.3), parar.set()))
    hilo.start()
    with pytest.raises(TraduccionCancelada):
        lim.esperar_turno(parar)  # la tercera tendría que esperar ~60 s
    hilo.join()


def test_cancelar_con_peticion_en_vuelo_es_inmediato():
    class ClienteLento(ClienteFalso):
        def generar(self, prompt, sistema=None, formato_json=False):
            time.sleep(5)
            return RespuestaLLM("tarde")

    parar = threading.Event()
    t = TraductorRolLLM(ClienteLento([]), "S", "en", ignore_cache=True, parar=parar)
    threading.Timer(0.3, parar.set).start()
    t0 = time.monotonic()
    with pytest.raises(TraduccionCancelada):
        t.do_llm_translate("a")
    assert time.monotonic() - t0 < 1.5


def test_cadena_de_respaldo_cambia_de_modelo_y_sigue():
    from pylore.proveedores import ErrorCredenciales

    principal = ClienteFalso([ErrorCuotaAgotada("dia")])
    respaldo1 = ClienteFalso([ErrorCredenciales("clave")])
    respaldo2 = ClienteFalso(["traducido por el respaldo"])
    for c, n in ((principal, "A"), (respaldo1, "B"), (respaldo2, "C")):
        c.etiqueta = n
    avisos = []
    t = TraductorRolLLM([principal, respaldo1, respaldo2], "S", "en", ignore_cache=True, al_cambiar_modelo=avisos.append)
    assert t.do_llm_translate("hola") == "traducido por el respaldo"
    assert t.modelo_actual == "C" and t.error_fatal is None
    assert len(avisos) == 2 and "«A»" in avisos[0] and "«C»" in avisos[1]


def test_sin_mas_respaldos_el_error_es_fatal():
    t = TraductorRolLLM([ClienteFalso([ErrorCuotaAgotada("dia")]), ClienteFalso([ErrorCuotaAgotada("dia")])], "S", "en", ignore_cache=True)
    with pytest.raises(ErrorCuotaAgotada):
        t.do_llm_translate("hola")
    assert isinstance(t.error_fatal, ErrorCuotaAgotada)


def test_limite_temporal_reduce_el_ritmo():
    t = _traductor([ErrorLimiteTemporal("rpm", 0.001), "ok"], rpm=20)
    t.do_llm_translate("a")
    assert t.limitador.rpm == 15


# --- Freno común ante saturación (503 «high demand» de Gemini) ------------------------------
class ClienteLento(ClienteLLM):
    """Responde según una función y apunta cuántas peticiones hay en vuelo a la vez."""

    def __init__(self, decidir, espera=0.05):
        self.modelo, self.decidir, self.espera = "lento", decidir, espera
        self.en_vuelo = self.maximo = self.llamadas = 0
        self._lock = threading.Lock()

    def generar(self, prompt, sistema=None, formato_json=False):
        with self._lock:
            self.llamadas += 1
            n = self.llamadas
            self.en_vuelo += 1
            self.maximo = max(self.maximo, self.en_vuelo)
        try:
            time.sleep(self.espera)
            r = self.decidir(n)
            if isinstance(r, Exception):
                raise r
            return RespuestaLLM(r, 1, 0, 1)
        finally:
            with self._lock:
                self.en_vuelo -= 1


def _en_hilos(t, n):
    salidas, errores = [], []

    def tarea(i):
        try:
            salidas.append(t.do_llm_translate(f"p{i}"))
        except Exception as exc:  # noqa: BLE001
            errores.append(exc)

    hilos = [threading.Thread(target=tarea, args=(i,)) for i in range(n)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(20)
    return salidas, errores


def test_la_saturacion_no_multiplica_las_peticiones():
    """Antes: 8 hilos × 8 reintentos rápidos. Ahora, tras el primer 503 todos esperan juntos y solo
    sale una petición de prueba a la vez hasta que el servicio responde."""
    estado = {"fallos": 0}

    def decidir(n):
        if n <= 8:  # la primera ronda (8 a la vez) cae en pleno pico de demanda
            estado["fallos"] += 1
            return ErrorServicio(SATURADO)
        return "ok"

    cliente = ClienteLento(decidir)
    t = TraductorRolLLM(cliente, "S", "en", ignore_cache=True, concurrencia=8)
    salidas, errores = _en_hilos(t, 8)
    assert not errores and salidas == ["ok"] * 8
    # Ocho fallos de la primera ronda (estaban en vuelo) y ninguno más: 8 + 8 correctas.
    assert cliente.llamadas == 16 and estado["fallos"] == 8
    assert t.metricas.saturaciones == 8 and t.freno.fallos == 0


def test_durante_la_racha_solo_va_una_peticion_a_la_vez():
    vistos = []  # peticiones en vuelo al llegar cada una de las de la racha

    def decidir(n):
        if n <= 4:
            vistos.append(cliente.en_vuelo)
        return ErrorServicio(SATURADO) if n <= 3 else "ok"

    cliente = ClienteLento(decidir, espera=0.02)
    t = TraductorRolLLM(cliente, "S", "en", ignore_cache=True, concurrencia=6)
    t.freno.salir(t.freno.entrar(threading.Event()), False)  # el servicio ya venía saturado
    salidas, errores = _en_hilos(t, 6)
    assert not errores and len(salidas) == 6
    assert vistos == [1, 1, 1, 1]  # tres pruebas fallidas y la buena, siempre de una en una
    assert cliente.llamadas == 9  # 3 fallos + 6 correctas: nadie más gastó peticiones en la racha
    assert cliente.maximo > 1  # cerrada la racha, vuelven a ir en paralelo


def test_saturacion_larga_pasa_al_siguiente_modelo(monkeypatch):
    monkeypatch.setattr(TraductorRolLLM, "PACIENCIA_SATURACION", 0.05)
    principal = ClienteLento(lambda n: ErrorServicio(SATURADO), espera=0.01)
    respaldo = ClienteLento(lambda n: "del respaldo", espera=0.0)
    principal.etiqueta, respaldo.etiqueta = "lite", "flash"
    avisos = []
    t = TraductorRolLLM([principal, respaldo], "S", "en", ignore_cache=True, al_cambiar_modelo=avisos.append)
    assert t.do_llm_translate("x") == "del respaldo"
    assert t.modelo_actual == "flash" and "saturado" in avisos[0]


def test_saturacion_larga_sin_respaldo_pausa_el_trabajo(monkeypatch):
    monkeypatch.setattr(TraductorRolLLM, "PACIENCIA_SATURACION", 0.05)
    cliente = ClienteLento(lambda n: ErrorServicio(SATURADO), espera=0.01)
    t = TraductorRolLLM(cliente, "S", "en", ignore_cache=True)
    with pytest.raises(ErrorSaturacion):
        t.do_llm_translate("x")
    assert isinstance(t.error_fatal, ErrorSaturacion)
    with pytest.raises(TraduccionCancelada):  # el resto de hilos ya no gasta más peticiones
        t.do_llm_translate("y")


def test_freno_no_alarga_la_pausa_por_peticiones_que_ya_estaban_en_vuelo():
    f = Freno(4)
    parar = threading.Event()
    gens = [f.entrar(parar) for _ in range(4)]
    for g in gens:  # las cuatro fallan a la vez: una sola pausa, no cuatro escalones
        f.salir(g, False)
    assert f.fallos == 1


def test_el_consumo_explica_por_que_fallaron(tmp_path, monkeypatch):
    from pylore import consumo

    monkeypatch.setattr(consumo.rutas, "carpeta_datos", lambda: tmp_path)
    cliente = ClienteLento(lambda n: ErrorServicio(SATURADO) if n == 1 else "ok", espera=0)
    cliente.proveedor_id = "gemini"
    TraductorRolLLM(cliente, "S", "en", ignore_cache=True).do_llm_translate("x")
    m = consumo.de_hoy(tmp_path)["gemini:lento"]
    assert (m["peticiones"], m["errores"], m["tipos_error"]) == (2, 1, {"saturado": 1})
