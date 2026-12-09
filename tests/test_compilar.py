"""Empaquetado: el zip portátil de Windows lleva la carpeta del programa dentro."""

import importlib.util
import zipfile
from pathlib import Path


def _compilar():
    ruta = Path(__file__).resolve().parents[1] / "empaquetado" / "compilar.py"
    spec = importlib.util.spec_from_file_location("compilar", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_zip_portatil(tmp_path):
    programa = tmp_path / "dist" / "PyLore"
    (programa / "_internal").mkdir(parents=True)
    (programa / "PyLore.exe").write_bytes(b"MZ")
    (programa / "_internal" / "base_library.zip").write_bytes(b"x")
    destino = tmp_path / "dist" / "PyLore-0.3.0-Windows-x64.zip"
    destino.write_bytes(b"viejo")  # se sustituye
    zip_hecho = _compilar().comprimir_portatil(programa, destino)
    assert zip_hecho == destino
    with zipfile.ZipFile(zip_hecho) as z:
        nombres = set(z.namelist())
    assert {"PyLore/PyLore.exe", "PyLore/_internal/base_library.zip"} <= nombres
