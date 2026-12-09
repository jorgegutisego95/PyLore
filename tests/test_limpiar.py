"""Script de limpieza: encuentra lo que deja PyLore y nunca incluye PDF ni traducciones."""

import importlib.util
import sys
from pathlib import Path

import pytest

RUTA = Path(__file__).resolve().parent.parent / "empaquetado" / "limpiar.py"
spec = importlib.util.spec_from_file_location("limpiar", RUTA)
limpiar = importlib.util.module_from_spec(spec)
sys.modules["limpiar"] = limpiar  # dataclasses necesita el módulo registrado
spec.loader.exec_module(limpiar)


@pytest.mark.skipif(sys.platform.startswith("win"), reason="rutas de Linux")
def test_grupos_y_versiones_antiguas(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    (tmp_path / ".local" / "share" / "pylore").mkdir(parents=True)
    (tmp_path / ".cache" / "babeldoc").mkdir(parents=True)
    escritorio = tmp_path / "Escritorio"
    (escritorio / "traducidos").mkdir(parents=True)
    (escritorio / "traducidos" / "manual-es.pdf").write_bytes(b"%PDF")
    (escritorio / "PyLore-2.2.1-x86_64.AppImage").write_bytes(b"x")
    actual = escritorio / f"PyLore-{limpiar._version_actual()}-x86_64.AppImage"
    actual.write_bytes(b"x")
    gs = {g.nombre.split(" (")[0]: g for g in limpiar.grupos(tmp_path)}
    assert gs["Datos de la aplicación instalada"].existentes == [tmp_path / ".local" / "share" / "pylore"]
    assert gs["Caché del motor de traducción"].existentes == [tmp_path / ".cache" / "babeldoc"]
    antiguas = [r for r in gs["Versiones antiguas de PyLore"].existentes if tmp_path in r.parents]  # no la dist/ real
    assert antiguas == [escritorio / "PyLore-2.2.1-x86_64.AppImage"]
    todas = [r for g in gs.values() for r in g.rutas]
    assert actual not in todas and not any(r.suffix == ".pdf" or "traducidos" in r.parts for r in todas)


def test_legible():
    assert limpiar.legible(500) == "500 B" and limpiar.legible(1536) == "1,5 KB" and limpiar.legible(3 * 1024**3) == "3,0 GB"
