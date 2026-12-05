"""Genera las propuestas de icono y portada de PyLore (SVG → PNG/ICO con PyMuPDF y Pillow).

Uso:
    python empaquetado/generar_iconos.py [carpeta_destino]

Crea, por cada propuesta: icono-N.svg, icono-N-<tamaño>.png, icono-N.ico y portada-N.png (1280×640).
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pymupdf
from PIL import Image

TAMANOS = (16, 24, 32, 48, 64, 128, 256, 512, 1024)


def d20(cx: float, cy: float, r: float, trazo: str, ancho: float, relleno: str = "none", cara: str = "none") -> str:
    """Dado de 20 caras visto de frente: hexágono exterior + triángulo central y aristas."""
    import math

    v = [(cx + r * math.cos(math.radians(a)), cy - r * math.sin(math.radians(a))) for a in (90, 30, -30, -90, -150, 150)]
    T, UR, LR, B, LL, UL = v
    a, b, c = (cx, cy - r * 0.42), (cx + r * 0.46, cy + r * 0.38), (cx - r * 0.46, cy + r * 0.38)
    p = lambda *pts: " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)  # noqa: E731
    lineas = [(a, T), (a, UL), (a, UR), (b, UR), (b, LR), (b, B), (c, UL), (c, LL), (c, B)]
    s = f'<polygon points="{p(*v)}" fill="{relleno}" stroke="{trazo}" stroke-width="{ancho}" stroke-linejoin="round"/>'
    s += f'<polygon points="{p(a, b, c)}" fill="{cara}" stroke="{trazo}" stroke-width="{ancho}" stroke-linejoin="round"/>'
    for (x1, y1), (x2, y2) in lineas:
        s += f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{trazo}" stroke-width="{ancho * 0.8:.1f}" stroke-linecap="round"/>'
    return s


def svg(contenido: str, w: int = 512, h: int = 512, defs: str = "") -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}"><defs>{defs}</defs>{contenido}</svg>'


def grad(id_: str, c1: str, c2: str) -> str:
    return f'<linearGradient id="{id_}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/></linearGradient>'


ICONOS: dict[str, tuple[str, str, str]] = {}  # nombre → (svg, color fondo portada 1, color 2)

# 1 · Dado carmesí con «Ñ» dorada (estilo grimorio)
ICONOS["1-dado-carmesi"] = (svg(
    '<rect x="16" y="16" width="480" height="480" rx="104" fill="#7a2416"/><circle cx="150" cy="120" r="260" fill="#ffffff" opacity=".07"/>'
    + d20(256, 262, 190, "#f6e7c8", 14, cara="#5c1a10")
    + '<text x="256" y="322" text-anchor="middle" font-family="serif" font-weight="bold" font-size="120" fill="#f2c14e">Ñ</text>',
    defs=grad("g", "#a8321f", "#4a0f08")), "#4a0f08", "#a8321f")

# 2 · Libro abierto con dado (azul noche)
ICONOS["2-libro-noche"] = (svg(
    '<rect x="16" y="16" width="480" height="480" rx="104" fill="#1a2a5c"/><circle cx="150" cy="120" r="260" fill="#ffffff" opacity=".07"/>'
    '<path d="M76 330 Q166 290 252 330 L252 430 Q166 392 76 430 Z" fill="#f7f1e3" stroke="#d7c9a6" stroke-width="6"/>'
    '<path d="M436 330 Q346 290 260 330 L260 430 Q346 392 436 430 Z" fill="#efe6d0" stroke="#d7c9a6" stroke-width="6"/>'
    '<g stroke="#b9a983" stroke-width="5" stroke-linecap="round"><line x1="104" y1="352" x2="226" y2="346"/><line x1="104" y1="376" x2="226" y2="370"/>'
    '<line x1="286" y1="346" x2="408" y2="352"/><line x1="286" y1="370" x2="408" y2="376"/></g>'
    + d20(256, 182, 118, "#f2c14e", 11, cara="#1d2a52"),
    defs=grad("g", "#24386f", "#0d1431")), "#0d1431", "#24386f")

# 3 · Pergamino con monograma «PL»
ICONOS["3-pergamino-pl"] = (svg(
    '<rect x="16" y="16" width="480" height="480" rx="104" fill="#f3e5c3"/>'
    '<rect x="40" y="40" width="432" height="432" rx="84" fill="none" stroke="#8a5a2b" stroke-width="10" stroke-dasharray="2 18" stroke-linecap="round"/>'
    + d20(256, 256, 176, "#8a5a2b", 9)
    + '<text x="256" y="300" text-anchor="middle" font-family="serif" font-weight="bold" font-size="132" fill="#5a3412">PL</text>'),
    "#c9a86a", "#f3e5c3")

# 4 · Escudo heráldico verde y oro
ICONOS["4-escudo-esmeralda"] = (svg(
    '<rect x="16" y="16" width="480" height="480" rx="104" fill="#155943"/><circle cx="150" cy="120" r="260" fill="#ffffff" opacity=".07"/>'
    '<path d="M256 58 L420 112 L420 250 Q420 382 256 456 Q92 382 92 250 L92 112 Z" fill="#0f3d2e" stroke="#e9c46a" stroke-width="12" stroke-linejoin="round"/>'
    + d20(256, 248, 124, "#e9c46a", 10, cara="#165c45")
    + '<text x="256" y="292" text-anchor="middle" font-family="serif" font-weight="bold" font-size="84" fill="#fff4d6">20</text>',
    defs=grad("g", "#1f7a5c", "#0a2a20")), "#0a2a20", "#1f7a5c")

# 5 · Minimalista: dado y flecha de traducción (A → Ñ)
ICONOS["5-traduccion-minimal"] = (svg(
    '<rect x="16" y="16" width="480" height="480" rx="104" fill="#1b1b1f"/>'
    + d20(256, 256, 196, "#3a3a44", 10)
    + '<text x="168" y="300" text-anchor="middle" font-family="sans-serif" font-weight="bold" font-size="128" fill="#ffffff">A</text>'
    '<text x="344" y="300" text-anchor="middle" font-family="sans-serif" font-weight="bold" font-size="128" fill="#ff7a59">Ñ</text>'
    '<line x1="222" y1="372" x2="290" y2="372" stroke="#ff7a59" stroke-width="12" stroke-linecap="round"/>'
    '<path d="M272 354 L292 372 L272 390" fill="none" stroke="#ff7a59" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>'),
    "#111114", "#2b2b33")

# 6 · Púrpura arcano con dado brillante
ICONOS["6-arcano"] = (svg(
    '<rect x="16" y="16" width="480" height="480" rx="104" fill="#3c1b78"/><circle cx="150" cy="120" r="260" fill="#ffffff" opacity=".07"/>'
    '<circle cx="256" cy="256" r="200" fill="none" stroke="#c9a7ff" stroke-width="4" stroke-dasharray="6 14" opacity=".7"/>'
    + d20(256, 256, 170, "#f4ecff", 12, cara="#6a35c9")
    + '<text x="256" y="300" text-anchor="middle" font-family="serif" font-weight="bold" font-size="104" fill="#ffd86b">Py</text>',
    defs=grad("g", "#5b2aa8", "#1d0b3d")), "#1d0b3d", "#5b2aa8")


def a_png(svg_texto: str, tamano: int) -> bytes:
    with pymupdf.open(stream=svg_texto.encode("utf-8"), filetype="svg") as doc:
        pag = doc[0]
        escala = tamano / pag.rect.width
        return pag.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=True).tobytes("png")


def portada(nombre: str, icono_svg: str, c1: str, c2: str) -> str:
    claro = nombre.startswith("3")
    texto, sub = ("#3b2410", "#5a3412") if claro else ("#ffffff", "#e8ddc8")
    interior = icono_svg.split("<defs>", 1)[1]
    defs_icono, cuerpo_icono = interior.split("</defs>", 1)
    cuerpo_icono = cuerpo_icono.rsplit("</svg>", 1)[0]
    return svg(
        '<rect width="1280" height="640" fill="' + c1 + '"/>'
        '<circle cx="300" cy="320" r="520" fill="' + c2 + '" opacity=".55"/>'
        '<g opacity=".08">' + "".join(d20(x, y, 70, "#ffffff" if not claro else "#3b2410", 4) for x, y in ((1150, 110), (1060, 560), (120, 560), (620, 70))) + "</g>"
        f'<g transform="translate(110 150) scale(0.66)">{cuerpo_icono}</g>'
        f'<text x="520" y="300" font-family="serif" font-weight="bold" font-size="132" fill="{texto}">PyLore</text>'
        f'<text x="524" y="372" font-family="sans-serif" font-size="38" fill="{sub}">Traductor de manuales de rol al castellano</text>'
        f'<text x="524" y="430" font-family="sans-serif" font-size="28" fill="{sub}" opacity=".85">PDF fiel y completo · Gemini · ChatGPT · Claude</text>',
        1280, 640, defs=grad("fondo", c1, c2) + defs_icono.replace('id="g"', 'id="g"'),
    )


def generar(destino: Path) -> list[Path]:
    destino.mkdir(parents=True, exist_ok=True)
    hechos = []
    for nombre, (icono, c1, c2) in ICONOS.items():
        base = destino / f"icono-{nombre}"
        base.with_suffix(".svg").write_text(icono, encoding="utf-8")
        imagenes = {}
        for t in TAMANOS:
            datos = a_png(icono, t)
            (destino / f"icono-{nombre}-{t}.png").write_bytes(datos)
            imagenes[t] = Image.open(io.BytesIO(datos)).convert("RGBA")
        imagenes[256].save(base.with_suffix(".ico"), sizes=[(t, t) for t in TAMANOS if t <= 256], append_images=[imagenes[t] for t in TAMANOS if t <= 256])
        p = portada(nombre, icono, c1, c2)
        (destino / f"portada-{nombre}.svg").write_text(p, encoding="utf-8")
        (destino / f"portada-{nombre}.png").write_bytes(a_png(p, 1280))
        hechos.append(base)
    # Hoja de contacto para comparar de un vistazo.
    hoja = Image.new("RGBA", (len(ICONOS) * 280 + 40, 320), (245, 242, 236, 255))
    for i, nombre in enumerate(ICONOS):
        hoja.paste(Image.open(destino / f"icono-{nombre}-256.png"), (40 + i * 280, 32), Image.open(destino / f"icono-{nombre}-256.png"))
    hoja.save(destino / "comparativa-iconos.png")
    return hechos


if __name__ == "__main__":
    carpeta = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Escritorio" / "PyLore-iconos"
    for h in generar(carpeta):
        print("Generado:", h.name)
    print("Carpeta:", carpeta)
