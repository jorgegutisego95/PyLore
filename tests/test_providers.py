import json

import pytest
from google.genai import errors

from pylore.providers import (
    ErrorCredenciales,
    ErrorCuotaAgotada,
    ErrorLimiteTemporal,
    ErrorPeticion,
    ErrorServicio,
    obtener_proveedor,
)
from pylore.providers.base import Secreto
from pylore.providers.gemini import traducir_error

MENSAJE_GOOGLE = "You exceeded your current quota, please check your plan and billing details."


def _error(codigo, quota_id=None, retry=None, mensaje=MENSAJE_GOOGLE):
    detalles = []
    if quota_id:
        detalles.append({"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                         "violations": [{"quotaId": quota_id, "quotaValue": "20", "quotaDimensions": {"model": "gemini-4-hydrogen"}}]})
    if retry:
        detalles.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry})
    cls = errors.ServerError if codigo >= 500 else errors.ClientError
    return cls(codigo, {"error": {"code": codigo, "message": mensaje, "status": "X", "details": detalles}})


def test_cuota_diaria_es_fatal_y_explica_el_limite():
    e = traducir_error(_error(429, "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "66556s"))
    assert isinstance(e, ErrorCuotaAgotada) and not e.reintentable
    assert "20 peticiones al día" in e.mensaje_usuario and "gemini-4-hydrogen" in e.mensaje_usuario


def test_limite_por_minuto_no_se_confunde_con_billing():
    # Regresión: el texto genérico de Google menciona «billing» también en límites por minuto.
    e = traducir_error(_error(429, "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "17s"))
    assert isinstance(e, ErrorLimiteTemporal) and e.reintentable
    assert e.espera_sugerida == pytest.approx(17)


@pytest.mark.parametrize(("codigo", "clase"), [(500, ErrorServicio), (503, ErrorServicio), (400, ErrorPeticion), (404, ErrorPeticion), (403, ErrorCredenciales)])
def test_clasificacion_de_errores_http(codigo, clase):
    assert isinstance(traducir_error(_error(codigo, mensaje="fallo")), clase)


def test_clave_no_valida():
    assert isinstance(traducir_error(_error(400, mensaje="API key not valid. Please pass a valid API key.")), ErrorCredenciales)


def test_errores_de_red_son_reintentables():
    class ReadTimeout(Exception):
        pass

    assert traducir_error(ReadTimeout("lento")).reintentable


def test_secreto_no_se_filtra():
    s = Secreto("AIzaSuperSecreta")
    assert "AIza" not in repr(s) and "AIza" not in str(s) and "AIza" not in json.dumps({"x": str(s)})
    assert s.revelar() == "AIzaSuperSecreta"


def test_estado_del_proveedor_sin_clave(carpeta_app):
    (carpeta_app / ".env").write_text("GEMINI_API_KEY=TU_API_KEY_DE_GEMINI\n", encoding="utf-8")
    p = obtener_proveedor("gemini")
    assert p.obtener_credenciales() is None
    assert p.estado()["configurado"] is False


def test_estado_del_proveedor_con_clave_no_expone_secreto(carpeta_app):
    (carpeta_app / ".env").write_text("GEMINI_API_KEY=AIzaClaveDePrueba1234567890\n", encoding="utf-8")
    estado = obtener_proveedor("gemini").estado()
    assert estado["configurado"] is True
    assert "AIzaClaveDePrueba1234567890" not in json.dumps(estado)


def test_proveedor_desconocido():
    with pytest.raises(ValueError):
        obtener_proveedor("no-existe")


def test_modelo_sin_cuota_en_el_plan():
    e = traducir_error(_error(429, mensaje=MENSAJE_GOOGLE + " Quota exceeded for metric: x, limit: 0, model: gemini-4-carbon"))
    assert isinstance(e, ErrorCuotaAgotada)
    assert "no está incluido en tu plan" in e.mensaje_usuario


def test_eleccion_del_modelo_ligero():
    from pylore.providers import obtener_proveedor

    gemini = obtener_proveedor("gemini")
    assert gemini.elegir_ligero(["gemini-4-hydrogen", "gemini-2.5-flash-lite", "gemini-3.5-flash-lite",
                                 "gemini-3.6-flash-lite-preview"]) == "gemini-3.5-flash-lite"
    assert gemini.elegir_ligero([]) == "gemini-3.5-flash-lite"  # reserva conocida
    # Sin ningún «flash-lite» estable no se elige un «flash»: se usa la reserva conocida.
    assert gemini.elegir_ligero(["gemini-3.8-flash", "gemini-3.6-flash"]) == "gemini-3.5-flash-lite"
    # Al configurar se propone el mejor modelo gratuito, no el ligero.
    assert gemini.recomendar(["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-carbon"]) == "gemini-3.8-flash"
    assert gemini.recomendar(["gemini-3.5-flash-lite"]) == "gemini-3.5-flash-lite"
    assert obtener_proveedor("anthropic").elegir_ligero(["claude-opus-5-5", "claude-haiku-5-5"]) == "claude-haiku-5-5"
    assert obtener_proveedor("openai").elegir_ligero(["modelo-grande", "modelo-mini", "modelo-nano"]) == "modelo-nano"
    assert obtener_proveedor("openai").elegir_ligero([]) == ""  # sin reserva fija
    assert gemini.info.plan_gratuito and not obtener_proveedor("openai").info.plan_gratuito


def test_motivo_legible_sin_nombres_de_clase():
    from pylore.providers.base import ErrorCuotaAgotada, ErrorServicio, motivo_legible

    assert motivo_legible(ErrorCuotaAgotada("x")) == "ha agotado su límite diario de peticiones"
    plan = ErrorCuotaAgotada("x")
    plan.permanente = True
    assert motivo_legible(plan) == "no está incluido en tu plan"
    assert motivo_legible(ErrorServicio("x")) == "no responde o está saturado"
    assert "Error" not in motivo_legible(RuntimeError("x"))
