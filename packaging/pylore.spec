# -*- mode: python ; coding: utf-8 -*-
# Receta de PyInstaller para PyLore (Windows, Linux y macOS).
#
#     pyinstaller --noconfirm --clean packaging/pylore.spec
#
# Genera dist/PyLore/ (modo carpeta: arranca más rápido que un único ejecutable y es más robusto
# con las bibliotecas nativas de Qt WebEngine, ONNX y BabelDOC). PyInstaller no compila de forma
# cruzada: el .exe se genera en Windows, el binario de Linux en Linux y PyLore.app en un Mac con
# Apple Silicon (ver .github/workflows).
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

RAIZ = Path(SPECPATH).parent  # noqa: F821 - SPECPATH lo define PyInstaller
EMPAQUETADO = RAIZ / "packaging"
ES_WINDOWS = sys.platform.startswith("win")
ES_MAC = sys.platform == "darwin"
VERSION = re.search(r'__version__ = "([^"]+)"', (RAIZ / "pylore" / "__init__.py").read_text(encoding="utf-8")).group(1)

datas = [
    (str(RAIZ / "pylore" / "web" / "static"), "pylore/web/static"),
    (str(RAIZ / "pylore" / "resources"), "pylore/resources"),
]
binaries = []
hiddenimports = (
    collect_submodules("pylore")
    + collect_submodules("uvicorn")
    + collect_submodules("keyring.backends")
    + ["webview.platforms.qt", "anthropic", "openai", "google.genai"]
)
datas += copy_metadata("keyring")

for paquete in ("babeldoc", "rapidocr", "tiktoken", "tiktoken_ext", "onnxruntime", "pymupdf", "hyperscan", "webview"):
    d, b, h = collect_all(paquete)
    datas += d
    binaries += b
    hiddenimports += h

if sys.platform.startswith("linux"):
    # Qt 6 necesita libxcb-cursor, que muchas distribuciones no traen instalada.
    for lib in (EMPAQUETADO / "linux-lib").glob("*.so*"):
        binaries.append((str(lib), "PyQt6/Qt6/lib"))

a = Analysis(  # noqa: F821
    [str(RAIZ / "pylore" / "__main__.py")],
    pathex=[str(RAIZ)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PySide2", "PySide6", "gi"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PyLore",
    console=False,  # sin ventana de terminal; los mensajes van a pylore.log
    icon=str(EMPAQUETADO / ("icon.icns" if ES_MAC else "icon.ico")),
    version=str(EMPAQUETADO / "version_windows.txt") if ES_WINDOWS and (EMPAQUETADO / "version_windows.txt").exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="PyLore")  # noqa: F821

if ES_MAC:
    # dist/PyLore.app: la aplicación de macOS (la carpeta dist/PyLore queda como paso intermedio).
    app = BUNDLE(  # noqa: F821
        coll,
        name="PyLore.app",
        icon=str(EMPAQUETADO / "icon.icns"),
        bundle_identifier="io.github.jorgegutisego95.pylore",
        version=VERSION,
        info_plist={
            "CFBundleName": "PyLore",
            "CFBundleDisplayName": "PyLore",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "14.0",  # Qt WebEngine (PyQt6) solo se publica para macOS 14 o posterior
            "LSApplicationCategoryType": "public.app-category.productivity",
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,  # modo oscuro del sistema
        },
    )
