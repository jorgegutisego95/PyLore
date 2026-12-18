"""Empaquetado: el zip portátil de Windows lleva la carpeta del programa dentro.

Script de limpieza: encuentra lo que deja PyLore y nunca incluye PDF ni traducciones.
"""

from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path

import pytest

# ─── compilar ──────────────────────────────────────────────────────────────────────────────────

def _compilar():
    ruta = Path(__file__).resolve().parents[1] / "packaging" / "build.py"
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
    assert {"PyLore/PyLore.exe", "PyLore/_internal/base_library.zip", "PyLore/_internal/portable.txt"} <= nombres  # guarda junto a sí
    assert "PyLore/portable.txt" not in nombres  # junto al ejecutable se borra por error
    assert not (programa / "_internal" / "portable.txt").exists()  # el instalador sale de la misma carpeta, sin la marca



def test_zip_de_macos_se_firma_y_se_comprime_con_ditto(tmp_path, monkeypatch):
    """PyLore.app se firma «ad hoc» (sin eso no abre en Apple Silicon) y se comprime con `ditto`, que
    conserva los enlaces simbólicos de los frameworks de Qt. El nombre es el que busca el actualizador."""
    from pylore import updater

    compilar = _compilar()
    ordenes = []
    monkeypatch.setattr(compilar, "ejecutar", lambda orden, **k: ordenes.append(orden))
    monkeypatch.setattr(compilar, "ES_MAC", True)
    monkeypatch.setattr(compilar, "DIST", tmp_path)
    final = compilar.empaquetar("0.6.0")
    app = str(tmp_path / "PyLore.app")
    assert ordenes == [["codesign", "--force", "--deep", "--sign", "-", app],
                       ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, str(final)]]
    assert updater.patron_archivo("macos").match(final.name)


def test_nombres_de_windows_los_reconoce_el_actualizador(tmp_path, monkeypatch):
    from pylore import updater

    compilar = _compilar()
    monkeypatch.setattr(compilar, "ES_MAC", False)
    monkeypatch.setattr(compilar, "ES_WINDOWS", True)
    monkeypatch.setattr(compilar, "DIST", tmp_path)
    (tmp_path / "PyLore").mkdir()
    portable = compilar.empaquetar("0.7.0")
    assert portable.name == "PyLore-0.7.0-Portable-Windows-x64.zip" and updater.patron_archivo("windows").match(portable.name)
    ordenes = []
    monkeypatch.setattr(compilar, "ejecutar", lambda orden, **k: ordenes.append(orden))
    instalador = compilar.crear_instalador("0.7.0", "ISCC.exe")
    assert updater.patron_archivo("windows-instalado").match(instalador.name)
    (orden,), = [ordenes]
    assert orden[0] == "ISCC.exe" and "/DVersion=0.7.0" in orden and orden[-1].endswith("pylore.iss")


def test_el_instalador_no_pide_administrador_ni_borra_datos():
    """Se instala en la carpeta del usuario (así el actualizador puede escribir) y coincide con lo que el
    programa espera: el nombre del exclusivo de «en marcha» y el archivo que deja `_internal` limpio."""
    from pylore import system

    texto = (Path(__file__).resolve().parents[1] / "packaging" / "pylore.iss").read_text(encoding="utf-8-sig")
    assert "PrivilegesRequired=lowest" in texto and r"DefaultDirName={localappdata}\Programs\PyLore" in texto
    assert f"AppMutex={system.NOMBRE_EN_MARCHA}" in texto
    assert r'Name: "{app}\_internal"' in texto
    assert r'Name: "{app}\portable.txt"' in texto  # instalada encima de una portable, guarda en la carpeta del usuario
    assert "[UninstallDelete]" not in texto  # desinstalar conserva ajustes, historial y traducciones


# ─── limpiar ───────────────────────────────────────────────────────────────────────────────────

RUTA = Path(__file__).resolve().parent.parent / "packaging" / "clean.py"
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


def test_la_publicacion_no_espera_al_mac():
    """GitHub a veces no tiene Mac libres y cancela ese trabajo: Windows y Linux se publican igual, y el zip
    de Mac se añade después a la misma versión, con su suma en SHA256SUMS.txt antes que el zip."""
    yaml = pytest.importorskip("yaml")
    raiz = Path(__file__).resolve().parents[1]
    trabajos = yaml.safe_load((raiz / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))["jobs"]
    assert set(trabajos["publicar"]["needs"]) == {"windows", "linux"}
    assert set(trabajos["publicar-macos"]["needs"]) == {"macos", "publicar"}
    assert any("packaging/subir_mac.sh" in p.get("run", "") for p in trabajos["publicar-macos"]["steps"])
    # «Compilar Mac» (a mano, para una versión ya publicada) sube con el mismo script.
    manual = yaml.safe_load((raiz / ".github" / "workflows" / "macos.yml").read_text(encoding="utf-8"))
    assert any("packaging/subir_mac.sh" in p.get("run", "") for p in manual["jobs"]["subir"]["steps"])


@pytest.mark.skipif(sys.platform.startswith("win"), reason="el script corre en Linux (GitHub Actions)")
def test_subir_mac_pone_la_suma_antes_que_el_zip(tmp_path):
    """El script con un `gh` de mentira: cambia la línea de Mac de SHA256SUMS.txt (si la había) por la
    suma del zip nuevo, conserva las demás y sube la suma antes que el zip."""
    import hashlib
    import os
    import subprocess

    mac = tmp_path / "mac"
    mac.mkdir()
    zip_mac = mac / "PyLore-0.7.0-macOS-arm64.zip"
    zip_mac.write_bytes(b"zip de mac")
    llamadas, subida = tmp_path / "llamadas.txt", tmp_path / "subida.txt"
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"""#!/bin/sh
echo "$*" >> "{llamadas}"
if [ "$2" = download ]; then
  printf 'aaa  PyLore-0.7.0-Windows-x64.zip\nviejo  PyLore-0.7.0-macOS-arm64.zip\n' > "$7/SHA256SUMS.txt"
fi
case "$4" in *SHA256SUMS.txt) cp "$4" "{subida}";; esac
""", encoding="utf-8")
    gh.chmod(0o755)
    raiz = Path(__file__).resolve().parents[1]
    entorno = {**os.environ, "PATH": f"{gh.parent}{os.pathsep}{os.environ['PATH']}"}
    subprocess.run(["sh", str(raiz / "packaging" / "subir_mac.sh"), "v0.7.0", str(mac)], env=entorno, check=True,
                   capture_output=True, timeout=30)
    suma = hashlib.sha256(b"zip de mac").hexdigest()
    assert subida.read_text().splitlines() == ["aaa  PyLore-0.7.0-Windows-x64.zip", f"{suma}  PyLore-0.7.0-macOS-arm64.zip"]
    ordenes = llamadas.read_text().splitlines()
    assert ordenes[0].startswith("release download v0.7.0 --pattern SHA256SUMS.txt")
    assert ordenes[1].startswith("release upload v0.7.0 ") and ordenes[1].endswith("SHA256SUMS.txt --clobber")
    assert ordenes[2] == f"release upload v0.7.0 {zip_mac} --clobber"
