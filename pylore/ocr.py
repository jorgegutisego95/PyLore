"""Detección de PDFs escaneados y OCR local previo (RapidOCR, sin enviar imágenes a internet)."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

import pymupdf

log = logging.getLogger("pylore.ocr")

MIN_CHARS_TEXTO = 40  # por debajo, una página con imágenes se considera escaneada


@dataclass
class AnalisisEscaneo:
    escaneado: bool
    paginas_sin_texto: int
    paginas_analizadas: int
    media_caracteres: float


def analizar_escaneo(pdf: Path, paginas: list[int]) -> AnalisisEscaneo:
    """Un PDF es «escaneado» si ≥80 % de las páginas tienen imágenes pero casi nada de texto."""
    sin_texto = 0
    total_chars = 0
    with pymupdf.open(pdf) as doc:
        for n in paginas:
            pagina = doc[n - 1]
            chars = len(pagina.get_text("text").strip())
            total_chars += chars
            tiene_imagen = bool(pagina.get_images(full=False))
            if chars < MIN_CHARS_TEXTO and tiene_imagen:
                sin_texto += 1
    analizadas = max(len(paginas), 1)
    media = total_chars / analizadas
    escaneado = sin_texto / analizadas >= 0.8 or (media < 15 and sin_texto > 0)
    return AnalisisEscaneo(escaneado, sin_texto, analizadas, media)


_motor_ocr = None
_lock_ocr = threading.Lock()


def _obtener_motor_ocr():
    """Carga RapidOCR una sola vez por proceso (la primera vez descarga sus modelos)."""
    global _motor_ocr
    with _lock_ocr:
        if _motor_ocr is None:
            from rapidocr import RapidOCR

            _motor_ocr = RapidOCR()
        return _motor_ocr


def aplicar_ocr(origen: Path, destino: Path, paginas: list[int], parar: threading.Event | None = None) -> int:
    """Añade una capa de texto invisible a las páginas sin texto. Devuelve cuántas se procesaron."""
    motor = _obtener_motor_ocr()
    escala = 2.0  # ~144 ppp: buena precisión sin disparar la memoria
    procesadas = 0
    with pymupdf.open(origen) as doc:
        for n in paginas:
            if parar is not None and parar.is_set():
                raise InterruptedError("OCR cancelado")
            pagina = doc[n - 1]
            if len(pagina.get_text("text").strip()) >= MIN_CHARS_TEXTO:
                continue
            pix = pagina.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=False)
            resultado = motor(pix.tobytes("png"))
            cajas = getattr(resultado, "boxes", None)
            textos = getattr(resultado, "txts", None)
            if cajas is None or textos is None or len(textos) == 0:
                log.warning("Página %d: el OCR no ha encontrado texto.", n)
                continue
            for caja, texto in zip(cajas, textos):
                texto = (texto or "").strip()
                if not texto:
                    continue
                xs = [float(p[0]) / escala for p in caja]
                ys = [float(p[1]) / escala for p in caja]
                alto = max(max(ys) - min(ys), 6.0)
                tam = max(4.0, min(alto * 0.85, 36.0))
                # render_mode=3: texto invisible sobre la imagen (seleccionable y traducible).
                pagina.insert_text(pymupdf.Point(min(xs), max(ys) - alto * 0.15), texto, fontsize=tam, render_mode=3)
            procesadas += 1
            log.info("Página %d: OCR con %d líneas de texto.", n, len(textos))
        doc.save(destino, garbage=3, deflate=True)
    return procesadas
