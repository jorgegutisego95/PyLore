"""Motor de traducción: lo que llega a la cola cuando el proveedor de IA falla."""

from __future__ import annotations

import pymupdf
import pytest

from pylore import config
from pylore.engine import pipeline
from pylore.engine.llm import ErrorSaturacion
from pylore.providers.base import ClienteLLM, ErrorCredenciales, ErrorCuotaAgotada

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
