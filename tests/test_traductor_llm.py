import threading
import time

import pytest

from pylore.motor.traductor_llm import LimitadorRPM, TraduccionCancelada, TraductorRolLLM
from pylore.proveedores import ClienteLLM, ErrorCuotaAgotada, ErrorLimiteTemporal, RespuestaLLM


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
