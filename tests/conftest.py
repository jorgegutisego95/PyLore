"""Configuración común de los tests: cada test usa una carpeta de app temporal."""

from __future__ import annotations

import sys
from pathlib import Path

import keyring
import pymupdf
import pytest
from keyring.backend import KeyringBackend

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


@pytest.fixture
def carpeta_app(tmp_path, monkeypatch):
    """Aísla .env, ajustes, historial y biblioteca en una carpeta temporal."""
    from pylore import rutas

    monkeypatch.setattr(rutas, "carpeta_app", lambda: tmp_path)
    for var in ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_THINKING_LEVEL"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def crear_pdf(ruta: Path, paginas: list[str], fuente: str = "tiro") -> Path:
    """PDF de texto simple: una cadena por página."""
    doc = pymupdf.open()
    for texto in paginas:
        p = doc.new_page(width=595, height=842)
        if texto:
            p.insert_textbox(pymupdf.Rect(50, 50, 545, 800), texto, fontname=fuente, fontsize=11)
    doc.save(ruta)
    doc.close()
    return ruta


@pytest.fixture
def fabrica_pdf(tmp_path):
    def _crear(nombre: str, paginas: list[str], fuente: str = "tiro") -> Path:
        return crear_pdf(tmp_path / nombre, paginas, fuente)

    return _crear


class LlaveroEnMemoria(KeyringBackend):
    """Llavero falso: los tests nunca tocan el llavero real del sistema."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.datos = {}

    def get_password(self, servicio, usuario):
        return self.datos.get((servicio, usuario))

    def set_password(self, servicio, usuario, clave):
        self.datos[(servicio, usuario)] = clave

    def delete_password(self, servicio, usuario):
        self.datos.pop((servicio, usuario), None)


@pytest.fixture(autouse=True)
def llavero():
    anterior = keyring.get_keyring()
    falso = LlaveroEnMemoria()
    keyring.set_keyring(falso)
    yield falso
    keyring.set_keyring(anterior)
