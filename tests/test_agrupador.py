"""Agrupación de lotes de BabelDOC en una sola petición (formato capturado de BabelDOC 0.7.1)."""

import json
import threading
import time

import pytest

from pylore.motor.agrupador import AgrupadorLotes, RespuestaNoRepartible, desmontar, montar, repartir
from pylore.proveedores.base import ClienteLLM, ErrorCuotaAgotada, RespuestaLLM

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
    from pylore.motor.traductor_llm import TraductorRolLLM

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
    from pylore.motor.traductor_llm import TraduccionCancelada

    parar = threading.Event()
    soltar = threading.Event()

    def enviar(p):
        soltar.wait(5)
        return traducir_eco(p)

    agrupador = AgrupadorLotes(enviar, max_lotes=2, ventana=0.1, parar=parar)
    resultado = {}

    def seguidor():
        try:
            agrupador.traducir(prompt_babeldoc(["B"]))
        except TraduccionCancelada as exc:
            resultado["e"] = exc

    lider = threading.Thread(target=lambda: agrupador.traducir(prompt_babeldoc(["A"])))
    lider.start()
    time.sleep(0.05)  # que el primero sea el líder (el que hace la petición)
    h = threading.Thread(target=seguidor)
    h.start()
    parar.set()
    h.join(3)
    soltar.set()
    lider.join(3)
    assert isinstance(resultado.get("e"), TraduccionCancelada)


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
    from pylore.proveedores.base import ErrorServicio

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
