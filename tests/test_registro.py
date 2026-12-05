import logging

from pylore import registro

CLAVE = "AIza" + "x" * 35


def test_oculta_claves_conocidas_y_por_patron():
    registro.registrar_secreto("mi-secreto-largo-123")
    texto = f"url?key={CLAVE} otro mi-secreto-largo-123 sk-ant-{'a' * 30}"
    limpio = registro.ocultar_secretos(texto)
    assert CLAVE not in limpio and "mi-secreto-largo-123" not in limpio and "sk-ant-" not in limpio
    assert "«clave oculta»" in limpio


def test_el_registro_no_escribe_la_clave(tmp_path):
    ruta = tmp_path / "prueba.log"
    registro.configurar_registro(ruta)
    logging.getLogger("pylore.test").error("Fallo con clave %s", CLAVE)
    try:
        raise ValueError(f"detalle {CLAVE}")
    except ValueError:
        logging.getLogger("pylore.test").exception("excepción")
    for h in logging.getLogger().handlers:
        h.flush()
    contenido = ruta.read_text(encoding="utf-8")
    assert CLAVE not in contenido
    assert contenido.count("«clave oculta»") >= 2
