"""Consumo diario de la API: se registra por petición y modelo, y se ve al agotarse la cuota."""

from pylore import consumo


def test_registra_por_modelo_y_dia(tmp_path):
    consumo.registrar("gemini", "gemini-3.5-flash-lite", True, 100, 0, 40, carpeta=tmp_path)
    consumo.registrar("gemini", "gemini-3.5-flash-lite", False, carpeta=tmp_path)
    consumo.registrar("gemini", "gemini-4-hydrogen", True, 10, 5, 2, carpeta=tmp_path)
    hoy = consumo.de_hoy(tmp_path)
    assert hoy["gemini:gemini-3.5-flash-lite"] == {"peticiones": 2, "correctas": 1, "errores": 1,
                                                   "tokens_entrada": 100, "tokens_razonamiento": 0, "tokens_salida": 40}
    assert hoy["gemini:gemini-4-hydrogen"]["tokens_razonamiento"] == 5
    r = consumo.resumen(tmp_path)
    assert r["dia"] == consumo.dia_de_cuota() and 0 < r["renovacion_en"] <= 25 * 3600


def test_traductor_registra_cada_peticion(tmp_path, monkeypatch):
    from pylore.motor.traductor_llm import TraductorRolLLM
    from pylore.proveedores.base import ClienteLLM, RespuestaLLM

    monkeypatch.setattr(consumo.rutas, "carpeta_datos", lambda: tmp_path)

    class Cliente(ClienteLLM):
        modelo = "modelo-x"
        proveedor_id = "gemini"

        def generar(self, prompt, sistema=None, formato_json=False):
            return RespuestaLLM("hola", 7, 3, 2)

    t = TraductorRolLLM(Cliente(), "sistema", "en", "es", ignore_cache=True)
    t.do_translate("hello")
    assert consumo.de_hoy(tmp_path)["gemini:modelo-x"]["tokens_entrada"] == 7


def test_metricas_se_suman_entre_reanudaciones():
    from pylore.trabajos import sumar_metricas

    assert sumar_metricas({"llamadas_api": 5, "modelo_final": "a"}, {"llamadas_api": 3, "modelo_final": "b"}) == \
        {"llamadas_api": 8, "modelo_final": "b"}
