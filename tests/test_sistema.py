"""Programas externos con el entorno limpio (sin las bibliotecas de la AppImage)."""

import os

from pylore import sistema


def test_quita_lo_del_paquete():
    paquete = os.path.join(os.sep, "tmp", ".mount_PyLore", "usr", "lib", "pylore", "_internal")
    env = {
        "LD_LIBRARY_PATH": os.pathsep.join([os.path.join(paquete, "PyQt6", "Qt6", "lib"), paquete]),
        "PATH": os.pathsep.join([paquete, os.path.join(os.sep, "usr", "bin")]),
        "QT_PLUGIN_PATH": os.path.join(paquete, "PyQt6", "Qt6", "plugins"),
        "SSL_CERT_FILE": os.path.join(paquete, "certifi", "cacert.pem"),
        "HOME": os.path.join(os.sep, "home", "jorge"),
    }
    limpio = sistema.entorno_externo(env, [os.path.dirname(os.path.dirname(paquete))])
    assert "LD_LIBRARY_PATH" not in limpio and "QT_PLUGIN_PATH" not in limpio and "SSL_CERT_FILE" not in limpio
    assert limpio["PATH"] == os.path.join(os.sep, "usr", "bin") and limpio["HOME"] == env["HOME"]


def test_recupera_el_valor_original():
    paquete = os.path.join(os.sep, "opt", "paquete")
    env = {"LD_LIBRARY_PATH": os.pathsep.join([paquete, "/usr/local/lib"]), "LD_LIBRARY_PATH_ORIG": "/usr/local/lib"}
    assert sistema.entorno_externo(env, [paquete])["LD_LIBRARY_PATH"] == "/usr/local/lib"


def test_sin_paquete_no_cambia_nada():
    env = {"LD_LIBRARY_PATH": "/usr/lib", "PATH": "/usr/bin"}
    assert sistema.entorno_externo(env, []) == env
