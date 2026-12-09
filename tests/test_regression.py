"""Prueba de regresión REAL (gasta cuota de la API). Solo se ejecuta si se pide:

    TRADUCTOR_PRUEBA_REAL=1 pytest tests/test_regresion_real.py
"""

import os
import shutil
from pathlib import Path

import pymupdf
import pytest

RAIZ = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(os.environ.get("TRADUCTOR_PRUEBA_REAL") != "1", reason="gasta cuota: usa TRADUCTOR_PRUEBA_REAL=1")


def test_cursivas_y_tablas_se_traducen(tmp_path):
    from pylore import config
    from pylore.engine.pipeline import MotorBabelDOC, OpcionesTraduccion

    pdf = tmp_path / "regresion.pdf"
    shutil.copy(RAIZ / "tests" / "regression" / "sample.pdf", pdf)
    r = MotorBabelDOC().traducir(pdf, OpcionesTraduccion(salida="mono", forzar=True), config.cargar_ajustes())
    texto = " ".join(p.get_text() for p in pymupdf.open(r.mono))
    for frase_original in ("Read aloud", "smells of salt", "Sunny and clear", "Light drizzle", "Hurricane", "Roll on this table"):
        assert frase_original not in texto, f"Sin traducir: {frase_original}"
    for intacto in ("1d20", "2d6", "1d6"):
        assert intacto in texto
    assert r.verificacion.estado == "ok", r.verificacion.como_dict()
