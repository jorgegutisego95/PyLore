"""Catálogo de traducciones de la interfaz (claves en español → pylore/resources/i18n/en.json).

Uso:
    python packaging/i18n_tool.py                 # muestra los textos que faltan en el catálogo
    python packaging/i18n_tool.py --todos         # todos los textos encontrados
    python packaging/i18n_tool.py add nuevas.json # añade {"texto en español": "English text", …}

Fuentes: el HTML de la interfaz (texto y atributos title/placeholder/aria-label/alt, salvo dentro
de translate="no"), los textos fijos de app.js y los t("…")/tx("…"), y los tr("…") de Python.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PAQUETE = RAIZ / "pylore"
ATRIBUTOS = {"title", "placeholder", "aria-label", "alt"}
_LETRA = re.compile(r"[A-Za-zÁÉÍÓÚáéíóúÑñ¿¡]")


def clave(texto: str) -> str:
    return " ".join(texto.split())


class _Html(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pila: list[tuple[str, bool]] = []
        self.textos: set[str] = set()

    def _excluido(self) -> bool:
        return any(no for _, no in self.pila)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        no = a.get("translate") == "no" or tag in ("script", "style")
        if tag not in ("meta", "link", "img", "input", "br", "hr", "source"):
            self.pila.append((tag, no))
        if not (no or self._excluido()):
            self.textos.update(clave(v) for k, v in attrs if k in ATRIBUTOS and v and _LETRA.search(v))

    def handle_endtag(self, tag):
        while self.pila:
            if self.pila.pop()[0] == tag:
                break

    def handle_data(self, data):
        if not self._excluido() and _LETRA.search(data):
            self.textos.add(clave(data))


def textos_html() -> set[str]:
    p = _Html()
    p.feed((PAQUETE / "web" / "static" / "index.html").read_text(encoding="utf-8"))
    return {t for t in p.textos if t}


# Literales de app.js que no son texto visible (clases CSS, cabeceras, teclas, métodos HTTP…).
_RUIDO = {"Escape", "(prefers-color-scheme: dark)", "ArrowLeft", "ArrowRight", "Content-Type", "DELETE", "Enter", "GET", "POST", "PUT",
          "Notification", "SCRIPT", "STYLE", "PyLore", "use strict", "boton enlace", "boton peligro", "boton secundario",
          "botonera compacta", "estado-conexion mal", "estado-conexion ok", "nota error", "nota info", "nota ok",
          "tarjeta estrecha", "tarjeta-proveedor opcion", "tenue pequeno", "recien-anadido", "0px 0px -70% 0px", "insignia gratis", "boton secundario vista-retraducir",
          "600px 0px", "Add", "Subtract", "input, select, textarea", "actual", "boton secundario aviso-revisar",
          "boton secundario vista-corregir", "ficha-portada sin-portada", "input, select, textarea, [contenteditable]"}
_RE_LLAMADA_T = re.compile(r"""\btx?\(\s*"((?:[^"\\]|\\.)*)\"""")
_RE_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')
_NO_UI = re.compile(r"^(#|\.|/|\[|input\[|pylore-|application/|text/|image/|X-|[a-z_]+$|[a-z-]+$)|\$\{|=>|=")


def textos_js() -> set[str]:
    codigo = (PAQUETE / "web" / "static" / "app.js").read_text(encoding="utf-8")
    codigo = re.sub(r"^\s*//.*$", "", codigo, flags=re.M)
    textos = {json.loads(f'"{m}"') for m in _RE_LLAMADA_T.findall(codigo)}
    for m in _RE_LITERAL.findall(codigo):
        texto = json.loads(f'"{m}"')
        if _LETRA.search(texto) and not _NO_UI.search(texto) and (" " in texto or texto[:1].isupper() or not texto[:1].isascii()):
            textos.add(texto)
    # Nombres de idioma del mapa IDIOMAS (en minúscula: «desde inglés»).
    bloque = re.search(r"const IDIOMAS = \{(.*?)\};", codigo, re.S)
    if bloque:
        textos.update(json.loads(f'"{m}"') for m in re.findall(r':\s*"((?:[^"\\]|\\.)*)"', bloque.group(1)))
    return {clave(t) for t in textos if clave(t) and clave(t) not in _RUIDO}


def textos_python() -> set[str]:
    textos: set[str] = set()
    for f in PAQUETE.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("tr", "N_") and n.args:
                a = n.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    textos.add(clave(a.value))
    sys.path.insert(0, str(RAIZ))
    from pylore import i18n  # nombres de los idiomas de destino que envía el servidor

    textos.update(i.nombre for i in i18n.DESTINOS)
    return textos


def todos() -> set[str]:
    return (textos_html() | textos_js() | textos_python()) - _RUIDO


CATALOGO = PAQUETE / "resources" / "i18n" / "en.json"


def anadir(nuevas_json: Path) -> None:
    """Añade traducciones {"texto en español": "English text"} manteniendo el orden alfabético."""
    actual = json.loads(CATALOGO.read_text(encoding="utf-8"))
    nuevas = json.loads(nuevas_json.read_text(encoding="utf-8"))
    comentario = {k: v for k, v in actual.items() if k.startswith("_")}
    resto = {k: v for k, v in actual.items() if not k.startswith("_")} | nuevas
    CATALOGO.write_text(json.dumps(comentario | dict(sorted(resto.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(nuevas)} traducciones añadidas; el catálogo tiene {len(resto)}.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["add"] and len(sys.argv) == 3:
        anadir(Path(sys.argv[2]))
        sys.exit(0)
    catalogo = json.loads(CATALOGO.read_text(encoding="utf-8")) if CATALOGO.exists() else {}
    claves = {clave(k) for k in catalogo}
    lista = sorted(todos()) if "--todos" in sys.argv else sorted(todos() - claves)
    print(json.dumps({t: catalogo.get(t, "") for t in lista}, ensure_ascii=False, indent=1))
