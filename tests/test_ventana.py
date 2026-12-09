"""Ventana propia: el parche de pywebview evita que PyLore se cierre al pedir un permiso."""

import pytest


def test_parche_de_permisos_de_pywebview():
    # exc_type=ImportError: también se salta si Qt existe pero faltan bibliotecas del sistema
    # (en GitHub Actions, Ubuntu sin libEGL.so.1); pytest ≥ 8.2 solo salta sin más ModuleNotFoundError.
    webview_qt = pytest.importorskip("webview.platforms.qt", reason="sin pywebview con Qt", exc_type=ImportError)
    pytest.importorskip("PyQt6.QtWebEngineCore", exc_type=ImportError)
    from pylore import iniciar

    iniciar._parchear_permisos_qt()
    assert webview_qt.BrowserView.WebPage.onFeaturePermissionRequested.__name__ == "denegar"


def test_errores_de_la_ventana_se_registran_en_vez_de_cerrar(caplog):
    from pylore import iniciar

    try:
        raise TypeError("fallo simulado en la ventana")
    except TypeError as exc:
        iniciar._registrar_error_de_ventana(type(exc), exc, exc.__traceback__)
    assert "Error sin capturar en la ventana" in caplog.text
