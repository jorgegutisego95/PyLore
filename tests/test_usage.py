"""Consumo diario de la API: se registra por petición y modelo, y se ve al agotarse la cuota."""

from pylore import usage


def test_registra_por_modelo_y_dia(tmp_path):
    usage.registrar("gemini", "gemini-3.5-flash-lite", True, 100, 0, 40, carpeta=tmp_path)
    usage.registrar("gemini", "gemini-3.5-flash-lite", False, carpeta=tmp_path, tipo_error="saturado")
    usage.registrar("gemini", "gemini-4-hydrogen", True, 10, 5, 2, carpeta=tmp_path)
    hoy = usage.de_hoy(tmp_path)
    assert hoy["gemini:gemini-3.5-flash-lite"] == {"peticiones": 2, "correctas": 1, "errores": 1,
                                                   "tokens_entrada": 100, "tokens_razonamiento": 0, "tokens_salida": 40,
                                                   "tipos_error": {"saturado": 1}}
    assert hoy["gemini:gemini-4-hydrogen"]["tokens_razonamiento"] == 5
    r = usage.resumen(tmp_path)
    assert r["dia"] == usage.dia_de_cuota() and 0 < r["renovacion_en"] <= 25 * 3600


def test_traductor_registra_cada_peticion(tmp_path, monkeypatch):
    from pylore.engine.llm import TraductorRolLLM
    from pylore.providers.base import ClienteLLM, RespuestaLLM

    monkeypatch.setattr(usage.system, "carpeta_datos", lambda: tmp_path)

    class Cliente(ClienteLLM):
        modelo = "modelo-x"
        proveedor_id = "gemini"

        def generar(self, prompt, sistema=None, formato_json=False):
            return RespuestaLLM("hola", 7, 3, 2)

    t = TraductorRolLLM(Cliente(), "sistema", "en", "es", ignore_cache=True)
    t.do_translate("hello")
    assert usage.de_hoy(tmp_path)["gemini:modelo-x"]["tokens_entrada"] == 7


def test_metricas_se_suman_entre_reanudaciones():
    from pylore.jobs import sumar_metricas

    assert sumar_metricas({"llamadas_api": 5, "modelo_final": "a"}, {"llamadas_api": 3, "modelo_final": "b"}) == \
        {"llamadas_api": 8, "modelo_final": "b"}


def test_limite_aprendido_y_prevision(tmp_path):
    # Aún no se conoce el límite: solo lo gastado hoy, sin suponer ninguno.
    assert usage.prevision("gemini", "lite", 100, tmp_path) == {"modelo": "lite", "limite": None, "usadas": 0, "quedan": None, "dias": None}
    assert usage.prevision("gemini", "lite", 0, tmp_path) is None
    for _ in range(30):
        usage.registrar("gemini", "lite", True, carpeta=tmp_path)
    usage.guardar_limite("gemini", "lite", carpeta=tmp_path)  # sin dato del servicio: lo gastado hoy
    assert usage.limites(tmp_path) == {"gemini:lite": 30}
    usage.guardar_limite("gemini", "lite", 500, carpeta=tmp_path)  # el servicio lo dice: manda
    assert usage.limites(tmp_path)["gemini:lite"] == 500
    assert usage.prevision("gemini", "lite", 400, tmp_path) == {"modelo": "lite", "limite": 500, "usadas": 30, "quedan": 470, "dias": 0}
    assert usage.prevision("gemini", "lite", 470, tmp_path)["dias"] == 0
    assert usage.prevision("gemini", "lite", 471, tmp_path)["dias"] == 2  # hoy + mañana
    assert usage.prevision("gemini", "lite", 1471, tmp_path)["dias"] == 4  # 470 hoy + 3 días de 500


def test_los_limites_no_cuentan_como_dia_ni_se_borran(tmp_path):
    import json

    usage.guardar_limite("gemini", "lite", 200, carpeta=tmp_path)
    datos = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    for i in range(40):  # 40 días antiguos: se recortan a 31, pero el límite se queda
        datos[f"2026-01-{i + 1:02d}" if i < 31 else f"2026-02-{i - 30:02d}"] = {"g:m": {"peticiones": i}}
    (tmp_path / "usage.json").write_text(json.dumps(datos), encoding="utf-8")
    usage.registrar("gemini", "lite", True, carpeta=tmp_path)
    datos = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    assert datos["_limites"] == {"gemini:lite": 200}
    assert len([k for k in datos if k[0].isdigit()]) == usage.DIAS_GUARDADOS
    hist = usage.historico(tmp_path)
    assert len(hist) == usage.DIAS_GUARDADOS and hist[-1]["dia"] == usage.dia_de_cuota()


def test_gemini_extrae_el_limite_diario_del_429():
    from types import SimpleNamespace

    from google.genai import errors

    from pylore.providers.gemini import traducir_error

    detalle = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": [{"violations": [{
        "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "500",
        "quotaDimensions": {"model": "gemini-3.5-flash-lite"}}]}]}}
    exc = errors.ClientError(429, detalle, SimpleNamespace(headers={}))
    err = traducir_error(exc)
    assert type(err).__name__ == "ErrorCuotaAgotada" and err.limite_diario == 500 and not err.permanente
