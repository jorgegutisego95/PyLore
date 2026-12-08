# PyLore en Android (autónomo, sin PC): investigación

Estado: **investigado, no empezado** (diciembre de 2026). Objetivo: un APK que traduzca en el propio
móvil, sin depender de un ordenador.

## El problema

PyLore funciona gracias a BabelDOC, que reconstruye cada página (maquetación, párrafos, fórmulas,
fuentes) y se apoya en unas 20 bibliotecas compiladas. Ninguna de las piezas clave publica versión
para Android en PyPI (comprobado el 2026-12-08: BabelDOC, PyMuPDF, onnxruntime, hyperscan, numpy…
solo tienen Windows, macOS y Linux).

Chaquopy (Python dentro de una app Android, código abierto) sí ofrece compiladas para Android parte
de ellas:

| Ya existe para Android (Chaquopy) | Habría que compilarla nosotros |
|---|---|
| numpy, scipy, scikit-learn, scikit-image, OpenCV, lxml, cryptography, psutil, shapely | **núcleo Rust de BabelDOC**, **PyMuPDF**, **onnxruntime (Python)**, uharfbuzz, freetype-py, rtree, tiktoken, pydantic-core, orjson, rapidfuzz/levenshtein, pyzstd |

`hyperscan` solo funciona en procesadores Intel/AMD (no en los ARM de los móviles), pero BabelDOC
solo lo usa para buscar términos del glosario: se puede sustituir por expresiones regulares normales.

## Caminos posibles

### A. Llevar el PyLore actual a Android con Python (recomendado para empezar)
- App Android con Chaquopy (o BeeWare Briefcase) que arranca el servidor de PyLore y muestra la
  interfaz web actual en un WebView (la interfaz ya es HTML: no hay que rehacerla; Qt no se usa).
- Hay que compilar para ARM64 las ~11 bibliotecas de la tabla. Las de Rust (núcleo de BabelDOC,
  tiktoken, pydantic-core, orjson) y C (PyMuPDF: MuPDF ya funciona en Android) son viables. La de
  más riesgo es **onnxruntime para Python**: Microsoft solo publica la versión Android para
  Java/Kotlin/C, no el módulo de Python.
- Ventaja: misma calidad que en el PC y un solo código. Inconvenientes: APK grande (los modelos de
  maquetación, ~300 MB, se descargarían la primera vez), traducción lenta en móviles modestos, y
  mantener esas compilaciones en cada actualización de BabelDOC.
- Esfuerzo estimado: **prueba de viabilidad de 3 a 5 días** (¿arranca BabelDOC en un emulador?) y,
  si sale bien, **de 3 a 6 semanas** hasta un APK publicable.

### B. App nativa en Kotlin
- MuPDF tiene biblioteca oficial para Android (AGPL, la misma licencia que PyLore), ONNX Runtime
  publica `onnxruntime-android` (MIT) para el modelo de maquetación, y el OCR puede hacerse en el
  propio móvil. Las llamadas a Gemini, OpenAI y Claude son HTTP normales.
- Pero habría que **reescribir el motor de recomposición de BabelDOC** (detectar párrafos, proteger
  fórmulas, elegir fuentes y volver a maquetar), que es justo lo que hace que la traducción conserve
  el aspecto del manual. Esfuerzo: **meses**, y con calidad inicial peor.

### C. App ligera que usa PyLore del PC
Descartada por ahora a petición del usuario (se quiere un APK autónomo).

## Siguiente paso propuesto

Prueba de viabilidad del camino A en GitHub Actions: compilar con Chaquopy un APK mínimo que importe
BabelDOC y traduzca una página del PDF de regresión en un emulador Android. El resultado dice qué
bibliotecas fallan y si el camino A es realista antes de invertir semanas.

## Fuentes
- [PEP 738: Android como plataforma de Python](https://peps.python.org/pep-0738/) y [Using Python on Android](https://docs.python.org/3.13/using/android.html)
- [PyPI acepta ruedas para iOS y Android](https://socket.dev/blog/pypi-now-supports-ios-and-android-wheels-for-mobile-python-development)
- [BeeWare: estado de las ruedas para móviles](https://beeware.org/mobile-wheels/)
- [Índice de paquetes de Chaquopy](https://chaquo.com/pypi-13.1/)
- [MuPDF para Android](https://mupdf.readthedocs.io/en/1.27.0/guide/using-with-android.html) y [licencia](https://mupdf.readthedocs.io/en/1.27.0/license.html)
- [ONNX Runtime para móviles](https://onnxruntime.ai/docs/tutorials/mobile) y [onnxruntime-android en Maven Central](https://central.sonatype.com/artifact/com.microsoft.onnxruntime/onnxruntime-android)
