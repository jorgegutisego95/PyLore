"""Motor LLM: agrupación de lotes de BabelDOC en una sola petición (formato capturado de BabelDOC 0.7.1),
freno común ante saturación, ritmo, reintentos, cadena de modelos y cancelación.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from pylore.engine.llm import (
    AgrupadorLotes,
    ErrorSaturacion,
    Freno,
    LimitadorRPM,
    RespuestaNoRepartible,
    TraduccionCancelada,
    TraductorRolLLM,
    desmontar,
    montar,
    repartir,
)
from pylore.providers import ClienteLLM, ErrorCuotaAgotada, ErrorLimiteTemporal, RespuestaLLM
from pylore.providers.base import ErrorProveedor, ErrorServicio

# ─── agrupador ─────────────────────────────────────────────────────────────────────────────────

INSTRUCCIONES = "You are a professional translator…\nFollow all rules strictly.\n\n## Output Format\nReturn a JSON array.\n\n"


def prompt_babeldoc(textos: list[str], pistas: list[str] = (), glosario: list[tuple[str, str]] = ()) -> str:
    """Prompt de lote con la misma estructura que genera BabelDOC."""
    partes = [INSTRUCCIONES, "## Contextual Hints for Better Translation\n"]
    partes += [f"{i}. {p}\n" for i, p in enumerate(pistas, 1)]
    if glosario:
        partes.append("\n\n## Glossary Tables\n\n### Glossary: glosario\n\n| Source Term | Target Term |\n|-------------|-------------|\n")
        partes += [f"| {o} | {t} |\n" for o, t in glosario]
    entradas = [{"id": i, "input": t, "layout_label": "plain text"} for i, t in enumerate(textos)]
    partes.append("\n\n\n\n## Here is the input:\n\n" + json.dumps(entradas, indent=2))
    return "".join(partes)


def traducir_eco(prompt: str) -> str:
    """Modelo falso: «traduce» poniendo ES delante, respetando ids."""
    entradas = json.loads(prompt.split("## Here is the input:")[1])
    return json.dumps([{"id": e["id"], "output": "ES " + e["input"]} for e in entradas])


def test_desmontar_y_montar_juntan_pistas_y_glosario_sin_repetir():
    a = desmontar(prompt_babeldoc(["Hello", "World"], ["First title: Crypt"], [("hit points", "puntos de golpe")]))
    b = desmontar(prompt_babeldoc(["Bye"], ["First title: Crypt", "Recent title: Weather"], [("attack roll", "tirada de ataque"), ("hit points", "puntos de golpe")]))
    assert a and b and a.base == b.base
    assert a.pistas == ["First title: Crypt"] and a.glosario == {"### Glossary: glosario": ["| hit points | puntos de golpe |"]}
    prompt, mapas = montar([a, b])
    assert mapas == [[0, 1], [2]]
    assert prompt.count("First title: Crypt") == 1 and "2. Recent title: Weather" in prompt
    assert prompt.count("| hit points | puntos de golpe |") == 1 and "| attack roll | tirada de ataque |" in prompt
    assert prompt.startswith(INSTRUCCIONES)
    assert [e["input"] for e in json.loads(prompt.split("## Here is the input:")[1])] == ["Hello", "World", "Bye"]


def test_prompt_que_no_es_un_lote():
    assert desmontar("Translate this: hello") is None
    assert desmontar(INSTRUCCIONES + "## Here is the input:\n\nno es json") is None


def test_repartir_devuelve_los_ids_originales():
    a, b = desmontar(prompt_babeldoc(["Hello", "World"])), desmontar(prompt_babeldoc(["Bye"]))
    prompt, mapas = montar([a, b])
    r = repartir("```json\n" + traducir_eco(prompt) + "\n```", [a, b], mapas)
    assert json.loads(r[0]) == [{"id": 0, "output": "ES Hello"}, {"id": 1, "output": "ES World"}]
    assert json.loads(r[1]) == [{"id": 0, "output": "ES Bye"}]
    with pytest.raises(RespuestaNoRepartible):
        repartir(json.dumps([{"id": 0, "output": "x"}]), [a, b], mapas)  # faltan ids
    with pytest.raises(RespuestaNoRepartible):
        repartir("Lo siento, no puedo", [a, b], mapas)


def lanzar_a_la_vez(agrupador, prompts):
    resultados, errores = [None] * len(prompts), [None] * len(prompts)
    barrera = threading.Barrier(len(prompts))

    def hilo(i):
        barrera.wait()
        try:
            resultados[i] = agrupador.traducir(prompts[i])
        except Exception as exc:  # noqa: BLE001
            errores[i] = exc

    hilos = [threading.Thread(target=hilo, args=(i,)) for i in range(len(prompts))]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(10)
    return resultados, errores


def test_lotes_simultaneos_van_en_una_sola_peticion():
    enviados = []
    agrupador = AgrupadorLotes(lambda p: enviados.append(p) or traducir_eco(p), max_lotes=8, ventana=2.0)
    prompts = [prompt_babeldoc([f"Texto {i}a", f"Texto {i}b"]) for i in range(6)]
    resultados, errores = lanzar_a_la_vez(agrupador, prompts)
    assert errores == [None] * 6
    assert len(enviados) == 1
    for i, r in enumerate(resultados):
        assert json.loads(r) == [{"id": 0, "output": f"ES Texto {i}a"}, {"id": 1, "output": f"ES Texto {i}b"}]
    assert agrupador.estadisticas.peticiones == 1 and agrupador.estadisticas.lotes == 6


def test_se_respeta_el_maximo_de_lotes():
    enviados = []
    agrupador = AgrupadorLotes(lambda p: enviados.append(p) or traducir_eco(p), max_lotes=3, ventana=2.0)
    resultados, errores = lanzar_a_la_vez(agrupador, [prompt_babeldoc([f"T{i}"]) for i in range(7)])
    assert errores == [None] * 7 and all(resultados)
    assert len(enviados) == 3  # 3 + 3 + 1


def test_respuesta_rota_reenvia_cada_lote_por_separado():
    enviados = []

    def enviar(p):
        enviados.append(p)
        return "[{\"id\": 0, \"output\": \"incompleta\"}]" if len(enviados) == 1 else traducir_eco(p)

    agrupador = AgrupadorLotes(enviar, max_lotes=8, ventana=2.0)
    prompts = [prompt_babeldoc([f"Uno {i}", f"Dos {i}"]) for i in range(3)]
    resultados, errores = lanzar_a_la_vez(agrupador, prompts)
    assert errores == [None] * 3
    assert len(enviados) == 4 and set(enviados[1:]) == set(prompts)  # 1 conjunta + 3 sueltas originales
    assert json.loads(resultados[2])[1]["output"] == "ES Dos 2"
    assert agrupador.estadisticas.sueltos == 3


def test_error_del_proveedor_llega_a_todos_los_lotes():
    def enviar(p):
        raise ErrorCuotaAgotada("cuota")

    agrupador = AgrupadorLotes(enviar, max_lotes=8, ventana=2.0)
    _, errores = lanzar_a_la_vez(agrupador, [prompt_babeldoc([f"T{i}"]) for i in range(4)])
    assert all(isinstance(e, ErrorCuotaAgotada) for e in errores)


def test_sin_agrupar_y_prompts_sueltos_van_directos():
    enviados = []
    agrupador = AgrupadorLotes(lambda p: enviados.append(p) or "ok", max_lotes=1)
    assert agrupador.traducir(prompt_babeldoc(["Hola"])) == "ok"
    assert AgrupadorLotes(lambda p: "directo").traducir("Translate: hi") == "directo"


class ClienteContador(ClienteLLM):
    modelo = "falso"

    def __init__(self):
        self.llamadas = 0

    def generar(self, prompt, sistema=None, formato_json=False):
        self.llamadas += 1
        return RespuestaLLM(traducir_eco(prompt), 100, 0, 10)


def test_traductor_agrupa_las_peticiones_de_babeldoc():
    from pylore.engine.llm import TraductorRolLLM

    cliente = ClienteContador()
    traductor = TraductorRolLLM(cliente, "sistema", "en", "es", ignore_cache=True, lotes_por_peticion=8)
    traductor.agrupador.ventana = 2.0
    _, errores = lanzar_a_la_vez(
        type("A", (), {"traducir": lambda self, p: traductor.do_llm_translate(p, {"request_json_mode": True})})(),
        [prompt_babeldoc([f"Frase {i}"]) for i in range(5)],
    )
    assert errores == [None] * 5
    assert cliente.llamadas == 1
    m = traductor.metricas_completas()
    assert m["llamadas_api"] == 1 and m["peticiones_conjuntas"] == 1 and m["lotes_agrupados"] == 5


def test_cancelar_mientras_se_espera_la_peticion_conjunta():
    from pylore.engine.llm import TraduccionCancelada

    parar, enviando, soltar = threading.Event(), threading.Event(), threading.Event()
    cancelados = []

    def enviar(p):
        enviando.set()
        soltar.wait(5)
        return traducir_eco(p)

    # Con la ventana larga, la petición solo sale cuando los dos lotes están en el grupo: no depende
    # de lo que tarde en arrancar cada hilo ni de cuál quede de líder.
    agrupador = AgrupadorLotes(enviar, max_lotes=2, ventana=10, ventana_maxima=10, parar=parar)

    def pedir(frase):
        try:
            agrupador.traducir(prompt_babeldoc([frase]))
        except TraduccionCancelada as exc:
            cancelados.append(exc)

    hilos = [threading.Thread(target=pedir, args=(frase,)) for frase in ("A", "B")]
    for h in hilos:
        h.start()
    assert enviando.wait(5)
    parar.set()
    limite = time.monotonic() + 3
    while not cancelados and time.monotonic() < limite:
        time.sleep(0.01)
    salio_sin_respuesta = len(cancelados) == 1  # el seguidor, con la petición aún en curso
    soltar.set()
    for h in hilos:
        h.join(3)
    assert salio_sin_respuesta


def test_lotes_escalonados_como_los_entrega_babeldoc():
    """BabelDOC entrega los lotes cada ~0,2 s: la espera deslizante los junta todos."""
    enviados = []
    agrupador = AgrupadorLotes(lambda p: enviados.append(p) or traducir_eco(p), max_lotes=8, ventana=0.5, ventana_maxima=4)
    resultados = []

    def hilo(i):
        time.sleep(0.2 * i)
        resultados.append(agrupador.traducir(prompt_babeldoc([f"T{i}"])))

    hilos = [threading.Thread(target=hilo, args=(i,)) for i in range(6)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(10)
    assert len(resultados) == 6 and len(enviados) == 1


def test_fallo_pasajero_de_la_conjunta_reenvia_por_separado():
    """Un 503 que agota los reintentos en la petición conjunta no debe llegar a BabelDOC (que
    retraduciría párrafo a párrafo): se reenvía cada lote por separado."""
    from pylore.providers.base import ErrorServicio

    enviados = []

    def enviar(p):
        enviados.append(p)
        if len(enviados) == 1:
            raise ErrorServicio("503 UNAVAILABLE high demand")
        return traducir_eco(p)

    agrupador = AgrupadorLotes(enviar, max_lotes=8, ventana=2.0)
    prompts = [prompt_babeldoc([f"Frase {i}"]) for i in range(4)]
    resultados, errores = lanzar_a_la_vez(agrupador, prompts)
    assert errores == [None] * 4
    assert len(enviados) == 5 and set(enviados[1:]) == set(prompts)
    assert json.loads(resultados[3]) == [{"id": 0, "output": "ES Frase 3"}]



# ─── traductor_llm ─────────────────────────────────────────────────────────────────────────────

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


def test_deshace_las_ligaduras_que_copia_el_modelo():
    """El PDF trae «Modiﬁer» con la ligadura «ﬁ» (un solo carácter) y el modelo la copia en
    «Modiﬁcador»: la letra del original recortada no la tiene y salía «Modi cador»."""
    t = _traductor(["Cartas de Modiﬁcador: aumenta la diﬁcultad", '[{"id": 0, "output": "Aﬄicción ﬂuida"}]'])
    assert t.do_llm_translate("prompt") == "Cartas de Modificador: aumenta la dificultad"
    assert t.traducir_aparte("prompt") == '[{"id": 0, "output": "Afflicción fluida"}]'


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
    from pylore.providers import ErrorCredenciales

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
    monkeypatch.setattr(TraductorRolLLM, "INTENTOS_SATURACION", 1)
    principal = ClienteLento(lambda n: ErrorServicio(SATURADO), espera=0.01)
    respaldo = ClienteLento(lambda n: "del respaldo", espera=0.0)
    principal.etiqueta, respaldo.etiqueta = "lite", "flash"
    avisos = []
    t = TraductorRolLLM([principal, respaldo], "S", "en", ignore_cache=True, al_cambiar_modelo=avisos.append)
    assert t.do_llm_translate("x") == "del respaldo"
    assert t.modelo_actual == "flash" and "no ha respondido" in avisos[0]


def test_tras_seis_fallos_seguidos_se_cambia_de_modelo_y_el_aviso_dice_por_que(monkeypatch):
    monkeypatch.setattr(Freno, "PASOS", (0.0,))  # sin esperas: lo que se prueba es cuántos intentos se hacen
    principal = ClienteLento(lambda n: ErrorServicio(SATURADO), espera=0.0)
    ligero = ClienteLento(lambda n: "del ligero", espera=0.0)
    principal.etiqueta, ligero.etiqueta = "flash", "flash-lite"
    avisos = []
    t = TraductorRolLLM([principal, ligero], "S", "en", ignore_cache=True, al_cambiar_modelo=avisos.append)
    assert t.INTENTOS_SATURACION == 6
    assert t.do_llm_translate("x") == "del ligero"
    assert principal.llamadas == 6 and t.modelo_actual == "flash-lite"
    assert avisos == ["«flash» no ha respondido tras varios intentos seguidos; se continúa con «flash-lite»."]


def test_saturacion_larga_sin_respaldo_pausa_el_trabajo(monkeypatch):
    monkeypatch.setattr(TraductorRolLLM, "INTENTOS_SATURACION", 1)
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
    from pylore import usage

    monkeypatch.setattr(usage.system, "carpeta_datos", lambda: tmp_path)
    cliente = ClienteLento(lambda n: ErrorServicio(SATURADO) if n == 1 else "ok", espera=0)
    cliente.proveedor_id = "gemini"
    TraductorRolLLM(cliente, "S", "en", ignore_cache=True).do_llm_translate("x")
    m = usage.de_hoy(tmp_path)["gemini:lento"]
    assert (m["peticiones"], m["errores"], m["tipos_error"]) == (2, 1, {"saturado": 1})


def test_los_textos_que_el_modelo_dejo_igual_no_se_vuelven_a_pedir():
    """BabelDOC toma «salida = entrada» como fallo y repite la petición párrafo a párrafo. Con nombres,
    créditos o líneas de índice el modelo los deja igual con razón: esas repeticiones se contestan en local.
    La prosa que vuelve igual sí se repite (puede ser un descuido del modelo)."""
    nombre = "Doug Kovacs"
    prosa = "The ghouls of Nehwon speak the language of scholars and nobles in the old city."
    respuesta_lote = json.dumps([{"id": 0, "output": nombre}, {"id": 1, "output": prosa},
                                 {"id": 2, "output": "Traducido"}])
    t = _traductor([respuesta_lote, "Los gules de Nehwon…"], lotes_por_peticion=1)
    t.do_llm_translate(prompt_babeldoc([nombre, prosa, "Something else"]), {"request_json_mode": True})
    suelto = "Output ONLY the translated es text.\n\nNow translate the following text:\n\n"
    assert t.do_llm_translate(suelto + nombre) == nombre
    assert t.do_translate(nombre) == nombre
    assert len(t.cliente.llamadas) == 1  # ninguna petición más para el nombre
    assert t.do_llm_translate(suelto + prosa) == "Los gules de Nehwon…"
    assert len(t.cliente.llamadas) == 2
    assert t.metricas.como_dict()["sin_cambios_evitadas"] == 2


def test_titulos_en_mayusculas_y_cabeceras_no_se_dan_por_traducidos():
    """«LANGUAGES OF NEHWON» (pág. 10 de Lankhmar) y «Page 8» volvían iguales en el lote y el atajo los
    daba por buenos: se quedaban en inglés. Solo nombres, números y códigos pueden quedarse igual."""
    from pylore.engine.llm import _no_hace_falta_traducir

    for igual in ("Fafhrd", "Gray Mouser", "1d6", "DC 15", "+2", "Lankhmar"):
        assert _no_hace_falta_traducir(igual), igual
    for traducir in ("LANGUAGES OF NEHWON", "Page 8", "Table 4-3", "Chapter IV", "the lost city"):
        assert not _no_hace_falta_traducir(traducir), traducir


def test_quita_caracteres_de_control():
    """Pág. 18 de Lankhmar: un «\\x07» antes de «Roll 1d6» salía como un rombo en la traducción."""
    from pylore.engine.llm import sin_control

    assert sin_control("Corruption:\x07Roll 1d6") == "Corruption:Roll 1d6"
    assert sin_control('[{"id": 1, "input": "\\u0007Roll 1d6"}]') == '[{"id": 1, "input": "Roll 1d6"}]'
    assert sin_control("línea\nsiguiente\tcon tab") == "línea\nsiguiente\tcon tab"
    assert sin_control('"\\u00e9"') == '"\\u00e9"'  # una «é» escrita en JSON no se toca


# ─── Arreglos de la salida del modelo ────────────────────────────────────────────────────────
@pytest.mark.parametrize(("entrada", "salida", "esperado"), [
    ("The OpenIng GambIt", "El gamBIto InIcIal", "EL GAMBITO INICIAL"),
    ("IntroductIon", "IntroduccIón", "INTRODUCCIÓN"),
    ("A LeveL 4 Adventure", "Una aventura de niveL 4", "UNA AVENTURA DE NIVEL 4"),
    ("<style id='1'>InsIdE thE ShIftIng TowEr</style> {v2}", "<style id='1'>DEnTro dE LA torre</style> {v2}",
     "<style id='1'>DENTRO DE LA TORRE</style> {v2}"),  # las marcas de BabelDOC no se tocan
    ("Captain McLeod met DeVries", "El capitán McLeod conoció a DeVries", "El capitán McLeod conoció a DeVries"),
    ("PyLore translates manuals for the GM and the NPCs", "PyLore traduce manuales", "PyLore traduce manuales"),
    ("an- ticipating the end", "an- ticipando el fin", "anticipando el fin"),
    ("pre- and post-war", "pre- y posguerra", "pre- y posguerra"),  # guion delante de una conjunción: se queda
    ("normal text", "texto- roto", "texto- roto"),  # el original no traía guiones rotos: no se toca
    ("x", "", ""),
])
def test_arreglar_salida(entrada, salida, esperado):
    from pylore.engine.llm import arreglar_salida

    assert arreglar_salida(entrada, salida) == esperado


def test_arreglar_respuesta_de_lote():
    from pylore.engine.llm import MARCA_ENTRADA, arreglar_respuesta_lote

    prompt = "Instrucciones\n" + MARCA_ENTRADA + json.dumps([{"id": 0, "input": "The JoB"}, {"id": 1, "input": "Hello there"}])
    respuesta = json.dumps([{"id": 0, "output": "El traBaJo"}, {"id": 1, "output": "Hola"}])
    assert json.loads(arreglar_respuesta_lote(prompt, respuesta)) == [{"id": 0, "output": "EL TRABAJO"}, {"id": 1, "output": "Hola"}]
    sin_cambios = json.dumps([{"id": 1, "output": "Hola"}])
    assert arreglar_respuesta_lote(prompt, sin_cambios) is sin_cambios
    assert arreglar_respuesta_lote(prompt, "no es JSON") == "no es JSON"
    assert arreglar_respuesta_lote("sin formato de lote", respuesta) == respuesta


def test_se_anotan_las_etiquetas_de_estilo_perdidas(caplog):
    """Una traducción que pierde <style id='N'> pierde la negrita: se cuenta y se apunta en el registro."""
    import logging

    from pylore.engine import llm

    antes = llm.etiquetas_perdidas
    prompt = "x\n" + llm.MARCA_ENTRADA + json.dumps([{"id": 0, "input": "the <style id='1'>Golem</style> attacks"},
                                                     {"id": 1, "input": "<style id='2'>DC</style> 15"}])
    respuesta = json.dumps([{"id": 0, "output": "el gólem ataca"}, {"id": 1, "output": "<style id='2'>CD</style> 15"}])
    with caplog.at_level(logging.INFO, logger="pylore.engine.llm"):
        llm.arreglar_respuesta_lote(prompt, respuesta)
    assert llm.etiquetas_perdidas == antes + 1 and "sin 1 etiqueta" in caplog.text


def test_negrita_por_nombre_de_letra():
    from pylore.engine import layout

    for nombre in ("CooperBlack", "Duvall-Heavy", "MinionPro-Semibold", "Garamond-Demi", "Book-Bold"):
        assert layout.estilo({"font": nombre, "flags": 0})[1], nombre
    assert not layout.estilo({"font": "BookAntiqua", "flags": 0})[1]


# ─── Avisos de espera (lo que ve quien mira la cola) ──────────────────────────────────────────
def test_avisa_mientras_espera_al_servicio_saturado_y_borra_el_aviso_al_contestar(monkeypatch):
    monkeypatch.setattr("pylore.engine.llm.Freno.PASOS", (0.3,))
    avisos: list[str] = []
    t = _traductor([ErrorServicio("503"), '{"ok": 1}'], al_esperar=avisos.append)
    assert t.traducir_aparte("x") == '{"ok": 1}'
    assert any("saturado" in a and " s" in a for a in avisos) and avisos[-1] == ""


def test_una_peticion_propia_lenta_dice_que_esta_esperando_la_respuesta(monkeypatch):
    monkeypatch.setattr(TraductorRolLLM, "AVISAR_TRAS", 0.2)
    avisos: list[str] = []

    class Lento(ClienteFalso):
        def generar(self, prompt, sistema=None, formato_json=False):
            time.sleep(0.8)
            return super().generar(prompt, sistema, formato_json)

    t = TraductorRolLLM(Lento(["ok"]), "S", "en", ignore_cache=True, al_esperar=avisos.append)
    t.traducir_aparte("x")
    assert avisos and "Esperando la respuesta" in avisos[0] and avisos[-1] == ""


def test_las_peticiones_propias_llevan_los_terminos_del_glosario_que_aparecen():
    t = _traductor(["[]", "[]"])
    t.terminos = [("Megastructure", "Megaestructura"), ("Hub", "Centro")]
    t.traducir_aparte('Translate: "Two megastructures" and "GitHub"')
    t.traducir_aparte("Translate: nothing here")
    (peticion, sistema, _), (_, sin_terminos, _) = t.clientes[0].llamadas
    assert sistema.startswith("SISTEMA") and "- Megastructure => Megaestructura" in sistema and "Hub" not in sistema
    assert peticion == 'Translate: "Two megastructures" and "GitHub"' and sin_terminos == "SISTEMA"


def test_agotados_los_intentos_de_otros_fallos_se_cambia_de_modelo(monkeypatch):
    monkeypatch.setattr("pylore.engine.llm.random.uniform", lambda a, b: 0.0)  # sin esperas entre intentos
    class ErrorRedCaida(ErrorProveedor):  # reintentable, pero no de saturación
        reintentable = True

    principal = ClienteLento(lambda n: ErrorRedCaida("sin red"), espera=0.0)
    ligero = ClienteLento(lambda n: "del ligero", espera=0.0)
    principal.etiqueta, ligero.etiqueta = "flash", "flash-lite"
    avisos = []
    t = TraductorRolLLM([principal, ligero], "S", "en", ignore_cache=True, al_cambiar_modelo=avisos.append)
    assert t.MAX_INTENTOS == 6
    assert t.do_llm_translate("x") == "del ligero"
    assert principal.llamadas == 6 and avisos == ["«flash» ha fallado; se continúa con «flash-lite»."]


def test_cambiar_al_respaldo_salta_a_el_modelo_de_ajustes_y_avisa():
    principal = ClienteLento(lambda n: "del principal", espera=0.0)
    intermedio = ClienteLento(lambda n: "del intermedio", espera=0.0)
    respaldo = ClienteLento(lambda n: "del respaldo", espera=0.0)
    principal.etiqueta, intermedio.etiqueta, respaldo.etiqueta = "flash", "otro", "flash-lite"
    avisos = []
    t = TraductorRolLLM([principal, intermedio, respaldo], "S", "en", ignore_cache=True, al_cambiar_modelo=avisos.append,
                        indice_respaldo=2)
    assert t.cambiar_al_respaldo() == "«flash» no contestaba; has cambiado a «flash-lite»."
    assert avisos == [t.cambios_de_modelo[0]] and t.modelo_actual == "flash-lite"
    assert t.do_llm_translate("x") == "del respaldo"
    with pytest.raises(ValueError, match="Ya se está usando"):  # un segundo clic no hace nada
        t.cambiar_al_respaldo()


def test_cambiar_al_respaldo_sin_respaldo_configurado_explica_que_hay_que_configurarlo():
    t = TraductorRolLLM([ClienteLento(lambda n: "x", espera=0.0)], "S", "en", ignore_cache=True)
    with pytest.raises(ValueError, match="No hay ningún modelo de respaldo configurado"):
        t.cambiar_al_respaldo()
    assert t.modelo_actual == "lento"


def test_cambiar_al_respaldo_libera_a_las_peticiones_que_esperaban_la_pausa(monkeypatch):
    principal = ClienteLento(lambda n: ErrorServicio(SATURADO), espera=0.0)
    respaldo = ClienteLento(lambda n: "del respaldo", espera=0.0)
    t = TraductorRolLLM([principal, respaldo], "S", "en", ignore_cache=True, indice_respaldo=1)
    resultado = []
    hilo = threading.Thread(target=lambda: resultado.append(t.do_llm_translate("x")))
    hilo.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not t.freno.fallos:
        time.sleep(0.01)
    assert t.freno.fallos  # el principal está saturado y la petición espera
    t.cambiar_al_respaldo()
    hilo.join(10)
    assert resultado == ["del respaldo"] and not hilo.is_alive()
