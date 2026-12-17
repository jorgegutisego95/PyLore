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


def test_version_publicada_sin_el_archivo_de_mac_todavia():
    """Windows y Linux se publican sin esperar al Mac (GitHub a veces no tiene Mac libres). Mientras el zip
    de Mac no esté, en Mac se avisa de la versión con su página, sin intentar instalar nada; y si llega el
    zip antes que su suma, tampoco se instala."""
    sin_mac = _version("v0.7.0")
    nov = A.elegir_version([sin_mac], "0.6.2", "macos")
    assert nov.version == "0.7.0" and nov.archivo == "" and nov.publico()["instalable"] is False
    with pytest.raises(A.ErrorActualizacion):
        A.descargar(nov, Path("no-se-usa"))
    con_mac = _version("v0.7.0", assets=("PyLore-{v}-Windows-x64.zip", "PyLore-{v}-macOS-arm64.zip", "SHA256SUMS.txt"))
    nov = A.elegir_version([con_mac], "0.6.2", "macos")
    assert nov.archivo == "PyLore-0.7.0-macOS-arm64.zip" and nov.publico()["instalable"] is True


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


def test_tipo_de_instalacion(monkeypatch, tmp_path):
    monkeypatch.setattr(A.system, "esta_empaquetado", lambda: False)
    assert A.tipo_instalacion() == "fuente"
    monkeypatch.setattr(A.system, "esta_empaquetado", lambda: True)
    monkeypatch.setattr(A.sys, "platform", "win32")
    monkeypatch.setattr(A.system, "carpeta_app", lambda: tmp_path)
    assert A.tipo_instalacion() == "windows"  # portable
    (tmp_path / "unins000.exe").write_bytes(b"MZ")  # lo deja el instalador
    assert A.tipo_instalacion() == "windows-instalado"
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
    texto = A.script_windows(4321, "0.5.0")
    assert texto.startswith("@echo off\r\nsetlocal DisableDelayedExpansion") and "chcp.com 65001" in texto
    assert "PyLore se está actualizando a la versión 0.5.0" in texto and "Se abrirá en cuanto acabe la actualización" in texto
    assert 'tasklist.exe /FI "PID eq 4321" /NH' in texto and 'find.exe " 4321 "' in texto
    # La espera no usa `timeout` (falla sin consola y la espera se saltaba): usa ping.
    assert "timeout" not in texto and "ping.exe -n 2 127.0.0.1" in texto
    assert "set PYINSTALLER_RESET_ENVIRONMENT=1" in texto
    # Las rutas van por variables de entorno: un «%» en el nombre de una carpeta no puede cambiarlas.
    assert ":\\" not in texto.replace("%SystemRoot%\\", "")
    # Solo `_internal` (la carpeta propia del programa) se sincroniza borrando; lo demás se copia sin borrar.
    assert texto.count("/MIR") == 1
    assert 'robocopy.exe "%PYLORE_NUEVA%\\_internal" "%PYLORE_APP%\\_internal" /MIR' in texto
    assert 'robocopy.exe "%PYLORE_NUEVA%" "%PYLORE_APP%" /XD "%PYLORE_NUEVA%\\_internal"' in texto
    assert texto.count("if errorlevel 8 goto fallo") == 2
    assert texto.count('start "" "%PYLORE_APP%\\PyLore.exe"') == 2  # se abre también si falla
    # Si PyLore no se cierra a tiempo no se copia nada (una copia a medias rompería el programa).
    assert "goto ocupado" in texto and texto.index(":ocupado") < texto.index(":fallo")
    assert texto.index(":esperar") < texto.index("robocopy") < texto.index('start ""')
    # Todos los programas con su ruta completa (nada de un «ping.exe» plantado en la carpeta).
    for programa in ("tasklist.exe", "find.exe", "ping.exe", "robocopy.exe", "chcp.com"):
        assert f"%SystemRoot%\\System32\\{programa}" in texto


def _zip_valido(tmp_path):
    return _zip(tmp_path, {"PyLore/PyLore.exe": b"exe", "PyLore/_internal/a.dll": b"dll"})


def test_pendiente_se_guarda_y_se_comprueba(tmp_path):
    zip_ruta = _zip_valido(tmp_path)
    A.guardar_pendiente(tmp_path, "9.0.0", zip_ruta)
    p = A.leer_pendiente(tmp_path)
    assert p == {"version": "9.0.0", "archivo": zip_ruta, "preparada": None}
    zip_ruta.write_bytes(b"danado")  # un archivo dañado (o cambiado) nunca se instala
    assert A.leer_pendiente(tmp_path) is None
    # Ya descomprimida: vale la carpeta si está completa (y dentro de la carpeta de trabajo).
    nueva = A.extraer_zip(_zip_valido(tmp_path), tmp_path / "new")
    A.guardar_pendiente(tmp_path, "9.0.0", zip_ruta, nueva)
    assert A.leer_pendiente(tmp_path)["preparada"] == nueva.resolve()
    (nueva / "PyLore.exe").unlink()  # a medias: no se instala
    assert A.leer_pendiente(tmp_path) is None
    (tmp_path / A.PENDIENTE).write_text("{roto", encoding="utf-8")
    assert A.leer_pendiente(tmp_path) is None
    assert A.leer_pendiente(tmp_path / "nada") is None


def test_lanzar_windows(tmp_path, monkeypatch):
    app = tmp_path / "50% dto" / "PyLore"  # un «%» en la ruta no debe llegar al script
    app.mkdir(parents=True)
    trabajo = tmp_path / "update"
    trabajo.mkdir()
    zip_ruta = _zip(trabajo, {"PyLore/PyLore.exe": b"exe", "PyLore/_internal/a.dll": b"dll"})
    nueva = A.preparar_instalacion("windows", zip_ruta, trabajo)
    assert nueva == trabajo / "new" / "PyLore" and (nueva / "PyLore.exe").is_file() and not zip_ruta.exists()
    A.guardar_pendiente(trabajo, "9.0.0", zip_ruta, nueva)
    lanzados = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **k: lanzados.append((args, k)))
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", r"C:\viejo")
    monkeypatch.setenv("_MEIPASS2", r"C:\viejo")
    script = A.lanzar_windows(nueva, app, trabajo, 99, "9.0.0")
    assert script.name == "install.cmd" and "PID eq 99" in script.read_text(encoding="utf-8")
    assert not (trabajo / A.PENDIENTE).exists()  # si algo falla después, no se reintenta en cada arranque
    (args, k), = lanzados
    assert args[0].endswith("cmd.exe") and args[1:] == ["/c", str(script)]
    assert k["creationflags"] & 0x10  # consola visible (CREATE_NEW_CONSOLE)
    assert "50% dto" not in script.read_text(encoding="utf-8")
    entorno = k["env"]
    assert entorno["PYLORE_APP"] == str(app) and entorno["PYLORE_NUEVA"].endswith("PyLore")
    assert entorno["PYINSTALLER_RESET_ENVIRONMENT"] == "1" and "_PYI_APPLICATION_HOME_DIR" not in entorno and "_MEIPASS2" not in entorno


def test_lanzar_appimage(tmp_path, monkeypatch):
    actual = tmp_path / "PyLore.AppImage"
    actual.write_bytes(b"vieja")
    nueva = tmp_path / "update" / "PyLore-9.0.0-x86_64.AppImage"
    nueva.parent.mkdir()
    nueva.write_bytes(b"nueva")
    lanzados = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **k: lanzados.append((args, k)))
    assert A.lanzar_appimage(nueva, actual, 77) == actual
    assert actual.read_bytes() == b"nueva"
    (args, k), = lanzados
    assert args[:2] == ["/bin/sh", "-c"] and args[-2:] == ["77", str(actual)] and k["start_new_session"]
    assert "APPIMAGE" not in k["env"] and k["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_instalar_al_arrancar(tmp_path, monkeypatch):
    """«Más tarde»: la descarga queda pendiente y se instala al abrir PyLore la siguiente vez."""
    trabajo = tmp_path / "update"
    trabajo.mkdir()
    monkeypatch.setattr(A.system, "carpeta_app", lambda: tmp_path / "app")
    (tmp_path / "app").mkdir()
    lanzados = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **k: lanzados.append(args))
    assert not A.instalar_al_arrancar(trabajo, "windows")  # nada pendiente
    zip_ruta = _zip(trabajo, {"PyLore/PyLore.exe": b"exe", "PyLore/_internal/a.dll": b"dll"})
    A.guardar_pendiente(trabajo, "0.0.1", zip_ruta)  # más vieja que esta versión: no se instala
    assert not A.instalar_al_arrancar(trabajo, "windows") and lanzados == []
    A.guardar_pendiente(trabajo, "99.0.0", zip_ruta)
    assert not A.instalar_al_arrancar(trabajo, "fuente")  # desde el código fuente, nunca
    assert A.instalar_al_arrancar(trabajo, "windows") and len(lanzados) == 1
    # Si la instalación falla, PyLore se abre igual con su versión y no lo reintenta cada vez.
    zip2 = _zip(trabajo, {"../fuera.txt": b"x", "PyLore/PyLore.exe": b"e"})
    A.guardar_pendiente(trabajo, "99.0.0", zip2)
    assert not A.instalar_al_arrancar(trabajo, "windows") and not (trabajo / A.PENDIENTE).exists()


def test_entorno_limpio(monkeypatch):
    for v in ("APPIMAGE", "APPDIR", "LD_LIBRARY_PATH", "PYTHONHOME", "_PYI_PARENT_PROCESS_LEVEL", "_MEIPASS2"):
        monkeypatch.setenv(v, "x")
    monkeypatch.setenv("HOME", "/home/ana")
    entorno = A.entorno_limpio()
    assert entorno["HOME"] == "/home/ana" and entorno["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert not {"APPIMAGE", "APPDIR", "LD_LIBRARY_PATH", "PYTHONHOME", "_PYI_PARENT_PROCESS_LEVEL", "_MEIPASS2"} & set(entorno)


# ─── Copia instalada en Windows ───────────────────────────────────────────────────────────────
def test_cada_copia_de_windows_descarga_lo_suyo():
    """El portable nuevo acaba como el de siempre, así las versiones ya repartidas lo siguen encontrando."""
    nombres = ("PyLore-{v}-Portable-Windows-x64.zip", "PyLore-{v}-Windows-x64-Setup.exe", "SHA256SUMS.txt")
    publicada = [_version("v9.0.0", assets=nombres)]
    assert A.elegir_version(publicada, "0.3.0", "windows").archivo == "PyLore-9.0.0-Portable-Windows-x64.zip"
    assert A.elegir_version(publicada, "0.3.0", "windows-instalado").archivo == "PyLore-9.0.0-Windows-x64-Setup.exe"


def test_la_copia_instalada_se_actualiza_con_el_instalador(tmp_path, monkeypatch):
    app = tmp_path / "50% dto" / "PyLore"
    app.mkdir(parents=True)
    trabajo = tmp_path / "update"
    trabajo.mkdir()
    instalador = trabajo / "PyLore-99.0.0-Windows-x64-Setup.exe"
    instalador.write_bytes(b"MZ")
    assert A.preparar_instalacion("windows-instalado", instalador, trabajo) is None and instalador.is_file()
    A.guardar_pendiente(trabajo, "99.0.0", instalador)
    lanzados = []
    monkeypatch.setattr(A.system, "carpeta_app", lambda: app)
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **k: lanzados.append((args, k)))
    assert A.aplicar_pendiente("windows-instalado", trabajo, pid=99)
    (args, k), = lanzados
    texto = (trabajo / "install.cmd").read_text(encoding="utf-8")
    assert args[1:] == ["/c", str(trabajo / "install.cmd")] and k["creationflags"] & 0x10
    assert k["env"]["PYLORE_SETUP"] == str(instalador) and k["env"]["PYLORE_APP"] == str(app)
    assert '"%PYLORE_SETUP%" /SILENT /SUPPRESSMSGBOXES /NORESTART /DIR="%PYLORE_APP%"' in texto
    assert "PID eq 99" in texto and texto.index(":esperar") < texto.index("PYLORE_SETUP") < texto.index('start ""')
    assert "50% dto" not in texto and "robocopy" not in texto
    assert not (trabajo / A.PENDIENTE).exists()


# ─── Actualizador completo (en segundo plano) ─────────────────────────────────────────────────
def _esperar(act, fases, limite=5.0):
    fin = time.time() + limite
    while time.time() < fin:
        if act.publico()["fase"] in fases:
            return act.publico()
        time.sleep(0.02)
    raise AssertionError(act.publico())


def test_actualizador_de_principio_a_fin(monkeypatch, tmp_path):
    """Disponible → Descargar ahora → descargada (pendiente) → Sí: se lanza el instalador. Al abrir de
    nuevo con la descarga pendiente, el actualizador la ofrece en vez de volver a descargarla."""
    datos = b"AppImage nueva"
    nov, rutas = _novedad(datos)
    nov.version = "99.0.0"
    monkeypatch.setattr(A, "comprobar", lambda tipo=None: nov)
    _red(monkeypatch, rutas)
    actual = tmp_path / "PyLore.AppImage"
    actual.write_bytes(b"vieja")
    monkeypatch.setenv("APPIMAGE", str(actual))
    lanzados = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **k: lanzados.append(args))
    act = A.Actualizador(tipo="appimage", carpeta_trabajo=tmp_path / "update")
    with pytest.raises(A.ErrorActualizacion):
        act.descargar()  # aún no se ha comprobado
    assert act.comprobar(esperar=True)["fase"] == "disponible"
    assert act.publico()["novedad"]["version"] == "99.0.0"
    act.descargar()
    assert _esperar(act, {"descargada", "error"})["fase"] == "descargada"
    assert actual.read_bytes() == b"vieja"  # descargar no instala nada todavía
    assert act.comprobar(forzar=True)["fase"] == "descargada"  # no vuelve a preguntar ni a descargar
    otra = A.Actualizador(tipo="appimage", carpeta_trabajo=tmp_path / "update")  # «Más tarde» y volver a abrir
    assert otra.publico()["fase"] == "descargada" and otra.publico()["novedad"]["version"] == "99.0.0"
    otra.limpiar_restos()
    assert (tmp_path / "update" / A.PENDIENTE).exists()  # la descarga pendiente no se borra al arrancar
    act.aplicar()
    assert actual.read_bytes() == datos and len(lanzados) == 1


def test_windows_descomprime_al_descargar_y_al_aceptar_instala_al_instante(monkeypatch, tmp_path):
    """Probado en Windows con la 0.5.0: tras «Sí» se descomprimían 431 MB dentro de la petición, sin aviso,
    y daba tiempo a pulsar «Más tarde». Ahora se descomprime al descargar (con su progreso): la
    actualización solo se ofrece cuando está lista, y aceptarla solo lanza el instalador."""
    zip_ruta = _zip_valido(tmp_path)
    datos = zip_ruta.read_bytes()
    nov, rutas = _novedad(datos)
    nov.version, nov.archivo = "99.0.0", zip_ruta.name
    rutas["https://github.com/s"] = f"{hashlib.sha256(datos).hexdigest()}  {nov.archivo}\n".encode()
    monkeypatch.setattr(A, "comprobar", lambda tipo=None: nov)
    _red(monkeypatch, rutas)
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.setattr(A.system, "carpeta_app", lambda: app)
    lanzados = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **k: lanzados.append((args, k)))
    trabajo = tmp_path / "update"
    act = A.Actualizador(tipo="windows", carpeta_trabajo=trabajo)
    act.comprobar(esperar=True)
    act.descargar()
    assert _esperar(act, {"descargada", "error"})["fase"] == "descargada"
    assert (trabajo / "new" / "PyLore" / "PyLore.exe").read_bytes() == b"exe"  # ya descomprimida
    assert not (trabajo / zip_ruta.name).exists()  # el zip ya no hace falta: no ocupa disco mientras espera
    otra = A.Actualizador(tipo="windows", carpeta_trabajo=trabajo)  # «Más tarde» y volver a abrir: sigue lista
    assert otra.publico()["fase"] == "descargada" and otra.publico()["novedad"]["version"] == "99.0.0"

    def sin_descomprimir(*_a, **_k):
        raise AssertionError("al aceptar ya no se descomprime nada")

    monkeypatch.setattr(A, "extraer_zip", sin_descomprimir)
    act.aplicar()
    (args, k), = lanzados
    assert args[1:] == ["/c", str(trabajo / "install.cmd")] and k["env"]["PYLORE_NUEVA"] == str(trabajo / "new" / "PyLore")


def test_actualizador_errores(monkeypatch, tmp_path):
    def falla(tipo=None):
        raise A.ErrorActualizacion("No se pudo comprobar si hay una versión nueva (¿sin conexión?).")

    monkeypatch.setattr(A, "comprobar", falla)
    act = A.Actualizador(tipo="appimage", carpeta_trabajo=tmp_path / "u")
    estado = act.comprobar(esperar=True)
    assert estado["fase"] == "error" and "conexión" in estado["mensaje"]
    with pytest.raises(A.ErrorActualizacion):
        act.aplicar()
    monkeypatch.setattr(A, "comprobar", lambda tipo=None: A.Novedad(version="9.9.9", pagina="p", beta=False))
    fuente = A.Actualizador(tipo="fuente", carpeta_trabajo=tmp_path / "f")
    assert fuente.comprobar(esperar=True)["fase"] == "disponible"
    with pytest.raises(A.ErrorActualizacion):
        fuente.descargar()


def test_limpiar_restos(tmp_path, caplog):
    carpeta = tmp_path / "update"
    carpeta.mkdir()
    (carpeta / "install.log").write_text("No se pudo actualizar PyLore.", encoding="utf-8")
    act = A.Actualizador(tipo="windows", carpeta_trabajo=carpeta)
    act.limpiar_restos()
    assert not carpeta.exists() and "falló" in caplog.text


def test_redirecciones_solo_dentro_de_github():
    """GitHub redirige las descargas a su almacenamiento: cada salto se comprueba, y github.com solo vale
    para las descargas de este repositorio."""
    manejador = A._SoloGitHub()
    peticion = A.urllib.request.Request("https://github.com/jorgegutisego95/PyLore/releases/download/v1/a.zip")
    for destino in ("http://objects.githubusercontent.com/x", "https://evil.example.com/a.zip",
                    "https://github.com/otro/repo/releases/download/v1/a.zip"):
        with pytest.raises(A.ErrorActualizacion):
            manejador.redirect_request(peticion, None, 302, "Found", {}, destino)
    assert manejador.redirect_request(peticion, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/x") is not None
    with pytest.raises(A.ErrorActualizacion):
        A._abrir("https://github.com/otro/repo/releases/download/v1/a.zip")


def test_zip_sin_internal_no_vale(tmp_path):
    with pytest.raises(A.ErrorActualizacion):
        A.extraer_zip(_zip(tmp_path, {"PyLore/PyLore.exe": b"exe"}), tmp_path / "n")


# ─── macOS ────────────────────────────────────────────────────────────────────────────────────
def test_tipo_de_instalacion_macos(monkeypatch, tmp_path):
    """Dentro de «PyLore.app» es «macos»; un ejecutable suelto en macOS no se actualiza solo."""
    monkeypatch.setattr(A.system, "esta_empaquetado", lambda: True)
    monkeypatch.setattr(A.sys, "platform", "darwin")
    ejecutable = tmp_path / "Aplicaciones" / "PyLore.app" / "Contents" / "MacOS" / "PyLore"
    ejecutable.parent.mkdir(parents=True)
    ejecutable.write_bytes(b"")
    monkeypatch.setattr(A.sys, "executable", str(ejecutable))
    assert A.tipo_instalacion() == "macos" and A.app_macos() == (tmp_path / "Aplicaciones" / "PyLore.app").resolve()
    monkeypatch.setattr(A.sys, "executable", str(tmp_path / "PyLore"))
    assert A.tipo_instalacion() == "fuente" and A.app_macos() is None
    assert A.patron_archivo("macos").match("PyLore-0.6.0-macOS-arm64.zip")
    assert not A.patron_archivo("macos").match("PyLore-0.6.0-Windows-x64.zip")


def _ditto_falso(monkeypatch):
    """`ditto` solo existe en macOS: aquí descomprime zipfile (lo que se comprueba es lo de alrededor)."""
    def run(args, **_k):
        assert args[:3] == ["/usr/bin/ditto", "-x", "-k"]
        with zipfile.ZipFile(args[3]) as z:
            z.extractall(args[4])
    monkeypatch.setattr(A.subprocess, "run", run)


def test_extraer_app(tmp_path, monkeypatch):
    _ditto_falso(monkeypatch)
    buena = _zip(tmp_path, {"PyLore.app/Contents/MacOS/PyLore": b"exe", "PyLore.app/Contents/Info.plist": b"plist"})
    assert A.extraer_app(buena, tmp_path / "new") == tmp_path / "new" / "PyLore.app"
    for miembros in ({"../fuera/PyLore.app/Contents/MacOS/PyLore": b"x"}, {"Otra.app/Contents/MacOS/Otra": b"x"}):
        (tmp_path / "PyLore-1.0.0-Windows-x64.zip").unlink()
        with pytest.raises(A.ErrorActualizacion):
            A.extraer_app(_zip(tmp_path, miembros), tmp_path / "new")


def test_lanzar_macos(tmp_path, monkeypatch):
    _ditto_falso(monkeypatch)
    app = tmp_path / "Aplicaciones" / "PyLore.app"
    app.mkdir(parents=True)
    trabajo = tmp_path / "update"
    trabajo.mkdir()
    zip_ruta = _zip(trabajo, {"PyLore.app/Contents/MacOS/PyLore": b"exe"})
    nueva = A.preparar_instalacion("macos", zip_ruta, trabajo)
    A.guardar_pendiente(trabajo, "9.0.0", zip_ruta, nueva)
    lanzados = []
    monkeypatch.setattr(A.subprocess, "Popen", lambda args, **k: lanzados.append((args, k)))
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "/viejo")
    script = A.lanzar_macos(nueva, app, trabajo, 99, "9.0.0")
    assert script.read_text(encoding="utf-8") == A.SCRIPT_MACOS
    assert not zip_ruta.exists() and not (trabajo / A.PENDIENTE).exists()
    (args, k), = lanzados
    assert args == ["/bin/sh", str(script), "99", str(trabajo / "new" / "PyLore.app"), str(app), str(trabajo / "install.log")]
    assert k["start_new_session"] and "_PYI_APPLICATION_HOME_DIR" not in k["env"]


@pytest.mark.skipif(os.name != "posix", reason="el script de macOS es de sh")
@pytest.mark.parametrize("nueva_existe", [True, False])
def test_script_macos_cambia_la_app_o_deja_la_vieja(tmp_path, nueva_existe):
    """El script de verdad (con sh): espera a que se cierre PyLore, pone la app nueva en su sitio y, si
    no puede, deja la vieja tal cual; en los dos casos vuelve a abrir la app. `open` y `xattr` se cambian
    por imitaciones que solo anotan: en Linux `/usr/bin/open` es `xdg-open` y abría la carpeta en el
    explorador."""
    import subprocess

    proceso = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    proceso.wait()  # un PID que ya ha terminado
    app = tmp_path / "PyLore.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "version").write_text("vieja")
    nueva = tmp_path / "new" / "PyLore.app"
    if nueva_existe:
        (nueva / "Contents").mkdir(parents=True)
        (nueva / "Contents" / "version").write_text("nueva")
    script = tmp_path / "install.sh"
    llamadas = tmp_path / "llamadas.txt"
    for orden in ("open", "xattr"):
        imitacion = tmp_path / orden
        imitacion.write_text(f'#!/bin/sh\necho "{orden} $*" >> "{llamadas}"\n', encoding="utf-8")
        imitacion.chmod(0o755)
    texto_script = A.SCRIPT_MACOS.replace("/usr/bin/open", str(tmp_path / "open")).replace("/usr/bin/xattr", str(tmp_path / "xattr"))
    assert "/usr/bin/" not in texto_script
    script.write_text(texto_script, encoding="utf-8")
    registro = tmp_path / "install.log"
    subprocess.run(["/bin/sh", str(script), str(proceso.pid), str(nueva), str(app), str(registro)], timeout=30, check=False)
    texto = registro.read_text(encoding="utf-8")
    assert (app / "Contents" / "version").read_text() == ("nueva" if nueva_existe else "vieja")
    assert not (tmp_path / "PyLore.app.anterior").exists()
    assert ("Actualización instalada." in texto) == nueva_existe and ("No se pudo" in texto) != nueva_existe
    assert f"open {app}" in llamadas.read_text(encoding="utf-8").splitlines()


def _zip_con_enlace(tmp_path, nombre: str, objetivo: str, extra: dict[str, bytes] | None = None) -> Path:
    import stat

    ruta = tmp_path / "PyLore-9.0.0-macOS-arm64.zip"
    ruta.unlink(missing_ok=True)
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("PyLore.app/Contents/MacOS/PyLore", b"exe")
        info = zipfile.ZipInfo(nombre)
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(info, objetivo)
        for n, datos in (extra or {}).items():
            z.writestr(n, datos)
    return ruta


def test_extraer_app_rechaza_enlaces_que_salen_de_la_app(tmp_path, monkeypatch):
    """Revisión de seguridad: un enlace simbólico del zip no puede apuntar fuera de PyLore.app ni llevar
    archivos «dentro» (ditto podría escribir a través de él). Los de Qt («Versions/Current → A») sí valen."""
    _ditto_falso(monkeypatch)
    qt = "PyLore.app/Contents/Frameworks/QtCore.framework/Versions/Current"
    assert A.extraer_app(_zip_con_enlace(tmp_path, qt, "A"), tmp_path / "new").name == "PyLore.app"
    malos = [("PyLore.app/Contents/Resources/x", "/Users/alguien", None),
             ("PyLore.app/Contents/Resources/x", "../../../../fuera", None),
             ("PyLore.app/Contents/Resources/x", "../MacOS", {"PyLore.app/Contents/Resources/x/.zshrc": b"x"})]
    for nombre, objetivo, extra in malos:
        with pytest.raises(A.ErrorActualizacion):
            A.extraer_app(_zip_con_enlace(tmp_path, nombre, objetivo, extra), tmp_path / "new")
