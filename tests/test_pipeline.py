"""Motor de traducción: lo que llega a la cola cuando el proveedor de IA falla."""

from __future__ import annotations

import json

import pymupdf
import pytest
from test_scanned import _escaneado, _OcrFalso

from pylore import config, pdftools, system
from pylore.engine import pipeline
from pylore.engine.llm import ErrorSaturacion
from pylore.providers.base import ClienteLLM, ErrorCredenciales, ErrorCuotaAgotada, RespuestaLLM

TEXTO = ("The ancient vault lies beneath the ruined temple. Adventurers who enter must face the guardian "
         "and solve the riddle of the three doors before the water rises and floods the lower halls.")


class ClienteQueFalla(ClienteLLM):
    """Falla siempre con el error dado (no gasta cuota ni usa ninguna clave)."""

    modelo = "falso"
    proveedor_id = "falso"

    def __init__(self, error: Exception) -> None:
        self.error = error

    def generar(self, prompt, sistema=None, formato_json=False):
        raise self.error


@pytest.fixture
def motor_sin_babeldoc(monkeypatch, carpeta_app):  # carpeta_app: el glosario de ejemplo no se crea en el proyecto
    """Motor cuyo BabelDOC «traduce» copiando las páginas tal cual: así el texto sigue en inglés y el paso
    de rescate de PyLore lo pide aparte a la IA, fuera de la comprobación de cada tramo."""
    motor = pipeline.MotorBabelDOC()
    motor._modelo_maquetacion = object()  # preparado: no carga los modelos de BabelDOC

    def ejecutar(self, pdf, cw, k, paginas, *_args) -> None:
        with pymupdf.open(pdf) as origen, pymupdf.open() as copia:
            for n in paginas:
                copia.insert_pdf(origen, from_page=n - 1, to_page=n - 1)
            copia.save(cw / f"chunk{k:04d}-mono.pdf")

    monkeypatch.setattr(pipeline.MotorBabelDOC, "_ejecutar_babeldoc", ejecutar)
    return motor


@pytest.mark.parametrize(("error", "esperado", "pausa"), [
    (ErrorSaturacion("503 UNAVAILABLE"), pipeline.ErrorSaturado, True),
    (ErrorCuotaAgotada("429 RESOURCE_EXHAUSTED"), pipeline.ErrorCuota, True),
    (ErrorCredenciales("401"), pipeline.ErrorTraduccion, False),
])
def test_un_fallo_del_proveedor_en_un_paso_aparte_llega_a_la_cola_como_error_del_trabajo(
        motor_sin_babeldoc, fabrica_pdf, tmp_path, monkeypatch, error, esperado, pausa):
    """Con el servicio saturado en el paso de tablas, la cola recibía el error del proveedor tal cual y
    el trabajo acababa en «Ha ocurrido un error inesperado» en vez de quedar en pausa."""
    pdf = fabrica_pdf("modulo.pdf", [TEXTO])
    monkeypatch.setattr(pipeline, "crear_cadena_clientes", lambda ajustes, preferido=None: [ClienteQueFalla(error)])
    opciones = pipeline.OpcionesTraduccion(lang_in="en", lang_out="es", salida="mono", forzar=True)
    with pytest.raises(pipeline.ErrorTraduccion) as fallo:
        motor_sin_babeldoc.traducir(pdf, opciones, config.Ajustes(), carpeta_trabajo=tmp_path / "trabajo")
    assert type(fallo.value) is esperado
    assert isinstance(fallo.value, pipeline.ErrorCuota) is pausa  # la cola pausa (espera y sigue) solo con estos
    assert fallo.value.mensaje_usuario == error.mensaje_usuario


class ClienteQueContesta(ClienteLLM):
    modelo = "respaldo"
    proveedor_id = "falso"

    def generar(self, prompt, sistema=None, formato_json=False):
        return RespuestaLLM("[]", 1, 0, 1)


def test_los_pasos_propios_se_anuncian_y_el_cambio_de_modelo_no_sale_repetido(motor_sin_babeldoc, fabrica_pdf, tmp_path,
                                                                             monkeypatch):
    """El aviso de cambio de modelo salía dos veces (como mensaje y en la lista de avisos) y, mientras
    PyLore traducía por su cuenta, la pantalla seguía en el último paso del motor."""
    pdf = fabrica_pdf("modulo.pdf", [TEXTO])
    cadena = [ClienteQueFalla(ErrorCuotaAgotada("429 RESOURCE_EXHAUSTED")), ClienteQueContesta()]
    monkeypatch.setattr(pipeline, "crear_cadena_clientes", lambda ajustes, preferido=None: cadena)
    opciones = pipeline.OpcionesTraduccion(lang_in="en", lang_out="es", salida="mono", forzar=True)
    vistos: list[pipeline.Progreso] = []
    motor_sin_babeldoc.traducir(pdf, opciones, config.Ajustes(), al_progresar=vistos.append, carpeta_trabajo=tmp_path / "t")
    assert "Repasando los párrafos sin traducir" in [p.etapa for p in vistos]
    cambios = {p.cambio_modelo for p in vistos if p.cambio_modelo}
    assert len(cambios) == 1 and not any(p.mensaje in cambios for p in vistos)


class ClienteDeEscaneados(ClienteLLM):
    """Contesta a la petición de páginas escaneadas con las respuestas dadas, en orden."""

    modelo = "falso"
    proveedor_id = "falso"

    def __init__(self, *respuestas) -> None:
        self.respuestas = list(respuestas)
        self.pedidos: list[list[str]] = []

    def generar(self, prompt, sistema=None, formato_json=False):
        ids = [e["id"] for e in json.loads(prompt.split("\n\n", 1)[1])]
        self.pedidos.append(ids)
        return RespuestaLLM(self.respuestas.pop(0)(ids), 1, 0, 1)


def _todo(ids):
    return json.dumps([{"id": i, "output": "Texto traducido al castellano."} for i in ids])


def _traducir_escaneado(motor, tmp_path, monkeypatch, cliente):
    monkeypatch.setattr(pipeline, "crear_cadena_clientes", lambda ajustes, preferido=None: [cliente])
    monkeypatch.setattr(pdftools, "_obtener_motor_ocr", _OcrFalso)
    pdf = _escaneado(tmp_path / "scan.pdf")
    opciones = pipeline.OpcionesTraduccion(lang_in="en", lang_out="es", salida="mono", forzar=True)
    return motor.traducir(pdf, opciones, config.Ajustes(), carpeta_trabajo=tmp_path / "t")


def test_una_respuesta_que_no_se_entiende_se_repite_y_se_guarda(motor_sin_babeldoc, tmp_path, monkeypatch):
    cliente = ClienteDeEscaneados(lambda _ids: "no soy JSON", _todo)
    resultado = _traducir_escaneado(motor_sin_babeldoc, tmp_path, monkeypatch, cliente)
    assert len(cliente.pedidos) == 2 and cliente.pedidos[0] == cliente.pedidos[1]
    assert (system.carpeta_datos() / "unreadable-reply.txt").read_text(encoding="utf-8") == "no soy JSON"
    assert resultado.verificacion.estado == "ok"


def test_una_pagina_escaneada_sin_traducir_sale_en_la_verificacion(motor_sin_babeldoc, tmp_path, monkeypatch):
    """En Solar_175 se perdieron 42 páginas y la verificación decía «OK»: un escaneado no tiene texto que comparar."""
    cliente = ClienteDeEscaneados(lambda _ids: "[]", lambda _ids: "[]")
    resultado = _traducir_escaneado(motor_sin_babeldoc, tmp_path, monkeypatch, cliente)
    assert resultado.verificacion.estado == "avisos"
    assert [p.pagina for p in resultado.verificacion.sospechosas] == [1]
    assert "La página escaneada se quedó sin traducir." in resultado.verificacion.sospechosas[0].motivos


def test_antes_de_traducir_se_dice_que_se_prepara_el_documento_y_cada_pagina_escaneada_se_cuenta(
        motor_sin_babeldoc, tmp_path, monkeypatch):
    """Tras el OCR la pantalla seguía con el mensaje del OCR mientras se buscaban tablas, figuras e iconos."""
    monkeypatch.setattr(pipeline, "crear_cadena_clientes", lambda ajustes, preferido=None: [ClienteDeEscaneados(_todo)])
    monkeypatch.setattr(pdftools, "_obtener_motor_ocr", _OcrFalso)
    pdf = _escaneado(tmp_path / "scan.pdf")
    opciones = pipeline.OpcionesTraduccion(lang_in="en", lang_out="es", salida="mono", forzar=True)
    vistos: list[pipeline.Progreso] = []
    motor_sin_babeldoc.traducir(pdf, opciones, config.Ajustes(), al_progresar=vistos.append, carpeta_trabajo=tmp_path / "t")
    preparando = [(p.etapa_actual, p.etapa_total, p.mensaje) for p in vistos if p.etapa == "Preparando el documento"]
    assert preparando == [(1, 4, "Buscando las letras capitales"), (2, 4, "Buscando las tablas"),
                          (3, 4, "Buscando mapas, portadas e ilustraciones"), (4, 4, "Buscando los párrafos con iconos")]
    assert (1, 1) in [(p.etapa_actual, p.etapa_total) for p in vistos if p.etapa == "Rehaciendo las páginas escaneadas"]
