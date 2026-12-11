"""Actualizador: versiones, elección del archivo, descarga verificada e instalación (sin red)."""

from __future__ import annotations

import hashlib
import io
import os
import time
import zipfile
from pathlib import Path

import pytest

from pylore import updater as A


# ─── Versiones ────────────────────────────────────────────────────────────────────────────────
def test_orden_de_versiones():
    orden = ["0.2.9", "0.3.0-beta.1", "0.3.0-beta.2", "0.3.0-beta.10", "0.3.0-rc.1", "0.3.0", "0.3.1", "0.10.0", "1.0.0"]
    claves = [A.clave_version(v) for v in orden]
    assert claves == sorted(claves) and len(set(claves)) == len(claves)
    assert A.clave_version("v0.3.0") == A.clave_version("0.3.0")
    assert A.clave_version("0.3") is None and A.clave_version("latest") is None and A.clave_version("1.2.3.4") is None
    assert A.es_mas_nueva("0.3.1", "0.3.0") and not A.es_mas_nueva("0.3.0", "0.3.0")
    assert not A.es_mas_nueva("basura", "0.3.0") and not A.es_mas_nueva("0.4.0", "basura")


def _version(etiqueta, pre=False, draft=False, assets=("PyLore-{v}-Windows-x64.zip", "PyLore-{v}-x86_64.AppImage", "SHA256SUMS.txt")):
    v = etiqueta.lstrip("v")
    return {"tag_name": etiqueta, "prerelease": pre, "draft": draft, "html_url": f"https://github.com/jorgegutisego95/PyLore/releases/tag/{etiqueta}",
            "assets": [{"name": a.format(v=v), "browser_download_url": f"https://github.com/jorgegutisego95/PyLore/releases/download/{etiqueta}/{a.format(v=v)}",
                        "size": 123} for a in assets]}


def test_elegir_version_estable_beta_y_borradores():
    versiones = [_version("v0.4.0-beta.1", pre=True), _version("v0.3.1"), _version("v0.5.0", draft=True), _version("v0.3.0"), {"tag_name": "nightly"}]
    nov = A.elegir_version(versiones, "0.3.0", "appimage")
    assert nov.version == "0.3.1" and not nov.beta
    assert nov.archivo == "PyLore-0.3.1-x86_64.AppImage" and nov.url.endswith(nov.archivo) and nov.url_sumas.endswith("SHA256SUMS.txt")
    assert nov.publico()["instalable"] is True
    # Quien usa una beta ve también las betas.
    assert A.elegir_version(versiones, "0.3.0-beta.3", "windows").version == "0.4.0-beta.1"
    assert A.elegir_version(versiones, "0.3.0-beta.3", "windows").archivo == "PyLore-0.4.0-beta.1-Windows-x64.zip"
    # Ya al día.
    assert A.elegir_version(versiones, "0.3.1", "windows") is None
    # Desde el código fuente: se avisa, pero no hay archivo que instalar.
    fuente = A.elegir_version(versiones, "0.3.0", "fuente")
    assert fuente.version == "0.3.1" and fuente.archivo == "" and fuente.publico()["instalable"] is False


def test_version_sin_sumas_no_es_instalable_y_pagina_segura():
    v = _version("v0.9.0", assets=("PyLore-{v}-x86_64.AppImage",))
    v["html_url"] = "https://malicioso.example.com/x"
    nov = A.elegir_version([v], "0.3.0", "appimage")
    assert nov.publico()["instalable"] is False
    assert nov.pagina == "https://github.com/jorgegutisego95/PyLore/releases/tag/v0.9.0"


def test_tipo_de_instalacion(monkeypatch):
    monkeypatch.setattr(A.system, "esta_empaquetado", lambda: False)
    assert A.tipo_instalacion() == "fuente"
    monkeypatch.setattr(A.system, "esta_empaquetado", lambda: True)
    monkeypatch.setattr(A.sys, "platform", "win32")
    assert A.tipo_instalacion() == "windows"
    monkeypatch.setattr(A.sys, "platform", "linux")
    monkeypatch.setenv("APPIMAGE", "/x/PyLore.AppImage")
    assert A.tipo_instalacion() == "appimage"
    monkeypatch.delenv("APPIMAGE")
    assert A.tipo_instalacion() == "fuente"


# ─── Red simulada ─────────────────────────────────────────────────────────────────────────────
class _Respuesta(io.BytesIO):
    def __init__(self, datos: bytes, largo: int | None = None):
        super().__init__(datos)
        self.headers = {"Content-Length": str(len(datos) if largo is None else largo)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _red(monkeypatch, rutas: dict[str, bytes | Exception], largos: dict[str, int] | None = None):
    pedidas = []

    def abrir(url, timeout=20.0):
        pedidas.append(url)
        if not url.startswith("https://"):
            raise A.ErrorActualizacion("no")
        valor = rutas[url]
        if isinstance(valor, Exception):
            raise valor
        return _Respuesta(valor, (largos or {}).get(url))

    monkeypatch.setattr(A, "_abrir", abrir)
    return pedidas


def test_abrir_solo_permite_github():
    for url in ("http://github.com/x", "https://evil.com/x", "https://github.com.evil.com/x", "file:///etc/passwd"):
        with pytest.raises(A.ErrorActualizacion):
            A._abrir(url)


def test_comprobar(monkeypatch):
    import json

    _red(monkeypatch, {f"{A.API}?per_page=20": json.dumps([_version("v9.0.0")]).encode()})
    assert A.comprobar("0.3.0", "windows").version == "9.0.0"
    _red(monkeypatch, {f"{A.API}?per_page=20": OSError("sin red")})
    with pytest.raises(A.ErrorActualizacion):
        A.comprobar("0.3.0", "windows")
    _red(monkeypatch, {f"{A.API}?per_page=20": b'{"message": "API rate limit exceeded"}'})
    with pytest.raises(A.ErrorActualizacion):
        A.comprobar("0.3.0", "windows")


def test_leer_sumas():
    h = "a" * 64
    texto = f"{h}  PyLore-1.0.0-x86_64.AppImage\n{'B' * 64} *PyLore-1.0.0-Windows-x64.zip\nbasura\n{'c' * 63}  corta.zip\n"
    assert A.leer_sumas(texto) == {"PyLore-1.0.0-x86_64.AppImage": h, "PyLore-1.0.0-Windows-x64.zip": "b" * 64}


def _novedad(datos: bytes, suma: str | None = None):
    nov = A.Novedad(version="1.0.0", pagina="p", beta=False, archivo="PyLore-1.0.0-x86_64.AppImage",
                    url="https://github.com/a", tamano=len(datos), url_sumas="https://github.com/s")
    suma = hashlib.sha256(datos).hexdigest() if suma is None else suma
    return nov, {"https://github.com/a": datos, "https://github.com/s": f"{suma}  {nov.archivo}\n".encode()}


def test_descarga_verificada(monkeypatch, tmp_path):
    datos = os.urandom(3 * (1 << 20) + 17)
    nov, rutas = _novedad(datos)
    _red(monkeypatch, rutas)
    avances = []
    ruta = A.descargar(nov, tmp_path, lambda h, t: avances.append((h, t)))
    assert ruta.read_bytes() == datos and avances[-1] == (len(datos), len(datos)) and len(avances) == 4
    assert not list(tmp_path.glob("*.part"))


def test_descarga_con_suma_distinta_no_deja_nada(monkeypatch, tmp_path):
    nov, rutas = _novedad(b"contenido", suma="0" * 64)
    _red(monkeypatch, rutas)
    with pytest.raises(A.ErrorActualizacion, match="no coincide"):
        A.descargar(nov, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_descarga_sin_suma_publicada(monkeypatch, tmp_path):
    nov, rutas = _novedad(b"x")
    rutas["https://github.com/s"] = b"0000  otro-archivo.zip\n"
    _red(monkeypatch, rutas)
    with pytest.raises(A.ErrorActualizacion, match="suma de comprobación"):
        A.descargar(nov, tmp_path)
    sin = A.Novedad(version="1", pagina="p", beta=False)
    with pytest.raises(A.ErrorActualizacion):
        A.descargar(sin, tmp_path)


def test_descarga_cortada_o_cancelada(monkeypatch, tmp_path):
    import threading

    nov, rutas = _novedad(b"abc")
    _red(monkeypatch, rutas, largos={"https://github.com/a": 10})
    with pytest.raises(A.ErrorActualizacion, match="cortó"):
        A.descargar(nov, tmp_path)
    parar = threading.Event()
    parar.set()
    _red(monkeypatch, rutas)
    with pytest.raises(A.ErrorActualizacion, match="cancelada"):
        A.descargar(nov, tmp_path, parar=parar)
    _red(monkeypatch, {**rutas, "https://github.com/a": ConnectionResetError("corte")})
    with pytest.raises(A.ErrorActualizacion, match="cortó"):
        A.descargar(nov, tmp_path)
    assert not list(tmp_path.glob("*.part"))


# ─── Instalación ──────────────────────────────────────────────────────────────────────────────
def test_instalar_appimage_sustituye_en_su_sitio(tmp_path):
    actual = tmp_path / "PyLore-0.3.0-x86_64.AppImage"
    actual.write_bytes(b"vieja")
    actual.chmod(0o755)
    nueva = tmp_path / "descarga" / "PyLore-1.0.0-x86_64.AppImage"
    nueva.parent.mkdir()
    nueva.write_bytes(b"nueva")
    assert A.instalar_appimage(nueva, actual) == actual
    assert actual.read_bytes() == b"nueva" and os.access(actual, os.X_OK)
    assert not nueva.exists() and sorted(p.name for p in tmp_path.iterdir()) == ["PyLore-0.3.0-x86_64.AppImage", "descarga"]
    with pytest.raises(A.ErrorActualizacion):
        A.instalar_appimage(nueva, tmp_path / "no-existe.AppImage")


def _zip(tmp_path, miembros: dict[str, bytes]) -> Path:
    ruta = tmp_path / "PyLore-1.0.0-Windows-x64.zip"
    with zipfile.ZipFile(ruta, "w") as z:
        for nombre, datos in miembros.items():
            z.writestr(nombre, datos)
    return ruta


def test_extraer_zip(tmp_path):
    ok = _zip(tmp_path, {"PyLore/PyLore.exe": b"exe", "PyLore/_internal/a.dll": b"dll"})
    carpeta = A.extraer_zip(ok, tmp_path / "nueva")
    assert (carpeta / "PyLore.exe").read_bytes() == b"exe"
    for malo in ({"../fuera.txt": b"x", "PyLore/PyLore.exe": b"e"}, {"PyLore/otra.txt": b"sin exe"}):
        with pytest.raises(A.ErrorActualizacion):
            A.extraer_zip(_zip(tmp_path, malo), tmp_path / "nueva2")
    assert not (tmp_path / "fuera.txt").exists()


def test_script_de_windows():
    texto = A.script_windows(Path(r"C:\Users\Ana\AppData\Local\PyLore\data\update\nueva\PyLore"), Path(r"D:\Programas\PyLore"), 4321,
                             Path(r"C:\x\instalar.log"))
    assert texto.startswith("@echo off\r\n") and "\r\n" in texto
    assert 'tasklist /FI "PID eq 4321"' in texto
    assert r'robocopy "C:\Users\Ana\AppData\Local\PyLore\data\update\nueva\PyLore" "D:\Programas\PyLore" /MIR' in texto
    for protegido in ("data", "window", "manuales", "portable.txt", ".env", "glossary.csv", "pylore.log"):
        assert f'"{protegido}"' in texto  # los datos del modo portátil nunca se borran
    assert "if errorlevel 8 goto fallo" in texto
    assert texto.count(r'start "" "D:\Programas\PyLore\PyLore.exe"') == 2  # se abre también si falla


def test_preparar_windows(tmp_path):
    app = tmp_path / "PyLore"
    app.mkdir()
    zip_ruta = _zip(tmp_path, {"PyLore/PyLore.exe": b"exe"})
    script = A.preparar_windows(zip_ruta, app, tmp_path / "update", 99)
    assert script.name == "install.cmd" and "PID eq 99" in script.read_text(encoding="utf-8")
    assert (tmp_path / "update" / "new" / "PyLore" / "PyLore.exe").is_file() and not zip_ruta.exists()


def test_reiniciar_sin_nada_preparado():
    with pytest.raises(A.ErrorActualizacion):
        A.reiniciar("fuente", None, None)
    with pytest.raises(A.ErrorActualizacion):
        A.reiniciar("appimage", None, None)


def test_entorno_limpio_para_la_appimage_nueva(monkeypatch):
    for v in ("APPIMAGE", "APPDIR", "LD_LIBRARY_PATH", "PYTHONHOME"):
        monkeypatch.setenv(v, "x")
    monkeypatch.setenv("HOME", "/home/ana")
    entorno = A._sin_entorno_appimage()
    assert entorno["HOME"] == "/home/ana" and not {"APPIMAGE", "APPDIR", "LD_LIBRARY_PATH", "PYTHONHOME"} & set(entorno)


# ─── Actualizador completo (en segundo plano) ─────────────────────────────────────────────────
def _esperar(act, fases, limite=5.0):
    fin = time.time() + limite
    while time.time() < fin:
        if act.publico()["fase"] in fases:
            return act.publico()
        time.sleep(0.02)
    raise AssertionError(act.publico())


def test_actualizador_appimage_de_principio_a_fin(monkeypatch, tmp_path):
    datos = b"AppImage nueva"
    nov, rutas = _novedad(datos)
    monkeypatch.setattr(A, "comprobar", lambda tipo=None: nov)
    _red(monkeypatch, rutas)
    actual = tmp_path / "PyLore.AppImage"
    actual.write_bytes(b"vieja")
    monkeypatch.setenv("APPIMAGE", str(actual))
    lanzados = []
    monkeypatch.setattr(A, "reiniciar", lambda tipo, instalada, script: lanzados.append((tipo, instalada, script)))
    act = A.Actualizador(tipo="appimage", carpeta_trabajo=tmp_path / "update")
    with pytest.raises(A.ErrorActualizacion):
        act.instalar()  # aún no se ha comprobado
    assert act.comprobar(esperar=True)["fase"] == "disponible"
    assert act.publico()["novedad"]["version"] == "1.0.0"
    assert act.comprobar()["fase"] == "disponible"  # comprobado hace nada: no vuelve a preguntar
    act.instalar()
    assert _esperar(act, {"lista", "error"})["fase"] == "lista"
    assert actual.read_bytes() == datos
    act.reiniciar()
    assert lanzados == [("appimage", actual, None)]


def test_actualizador_errores(monkeypatch, tmp_path):
    def falla(tipo=None):
        raise A.ErrorActualizacion("No se pudo comprobar si hay una versión nueva (¿sin conexión?).")

    monkeypatch.setattr(A, "comprobar", falla)
    act = A.Actualizador(tipo="appimage", carpeta_trabajo=tmp_path / "u")
    estado = act.comprobar(esperar=True)
    assert estado["fase"] == "error" and "conexión" in estado["mensaje"]
    with pytest.raises(A.ErrorActualizacion):
        act.reiniciar()
    # Desde el código fuente nunca se instala.
    monkeypatch.setattr(A, "comprobar", lambda tipo=None: A.Novedad(version="9.9.9", pagina="p", beta=False))
    fuente = A.Actualizador(tipo="fuente", carpeta_trabajo=tmp_path / "f")
    assert fuente.comprobar(esperar=True)["fase"] == "disponible"
    with pytest.raises(A.ErrorActualizacion):
        fuente.instalar()


def test_limpiar_restos(tmp_path, caplog):
    carpeta = tmp_path / "update"
    carpeta.mkdir()
    (carpeta / "install.log").write_text("No se pudo actualizar PyLore.", encoding="utf-8")
    act = A.Actualizador(tipo="windows", carpeta_trabajo=carpeta)
    act.limpiar_restos()
    assert not carpeta.exists() and "falló" in caplog.text
