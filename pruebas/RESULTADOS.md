# Resultados de las pruebas (5 de diciembre de 2026)

Equipo: Linux Mint 22.3, 4 núcleos, 7,7 GB de RAM. La clave de Gemini usada respondió con cuotas del
**nivel gratuito** (`quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier`), aunque el usuario
tiene una clave de pago: probablemente el proyecto de Google Cloud de esa clave no tiene la facturación activada.

> Las capturas de páginas del manual comercial (`antes_p*.png`, `next_p*.png`) se conservan solo en
> local por derechos de autor; en el repositorio están las del PDF sintético `regresion_rol.pdf`.

## Cursivas y tablas: antes y después

| Prueba | Motor anterior (pdf2zh 1.9.11) | Motor nuevo (BabelDOC 0.7.1) |
|---|---|---|
| PDF sintético (`regresion_rol.pdf`), pág. 1: párrafo en cursiva | **Sin traducir** («Read aloud: The air smells…») | Traducido («Leer en voz alta: El aire huele a sal…») |
| PDF sintético, pág. 2: tabla | **Toda sin traducir** | Traducida completa (`despues_regresion_p2.png`) |
| Manual real, pág. 6 (cursivas + 2 tablas) | 61 % del texto sin traducir (`antes_p6.png`) | 0 bloques en inglés (`next_p6.png`) |
| Manual real, pág. 12 (cursivas + fichas) | 14 % sin traducir (`antes_p12.png`) | 0 % sin traducir (`next_p12.png`) |
| Notación de dados (1d20, 2d6+3, 1d8+3) | Conservada | Conservada |

Las capturas «después» del manual real (`next_p*.png`) se hicieron con BabelDOC 0.7.1 a través de
pdf2zh-next, todavía **sin** el traductor ni el prompt propios. La prueba real con el motor
definitivo y `gemini-4-hydrogen` queda pendiente de cuota (ver abajo).

## Tiempos, llamadas y errores

| Prueba (2 páginas) | Configuración | Tiempo | Llamadas OK | Errores / reintentos | Texto sin traducir |
|---|---|---|---|---|---|
| Sintético | **Antes**: pdf2zh 1.9.11, flash-lite, 2 hilos | 26,9 s* | 9 | 0 | **46 %** |
| Sintético | **Después**: v2, gemini-3.5-flash, medium | 28,5 s | 7 | 0 | 0 % (verificación OK) |
| Sintético | **Después**: v2, gemini-4-hydrogen, medium | 630 s | 7 | 2 (1 petición colgada 5,5 min + 1 × 503) | 0 % (verificación OK) |
| Sintético, repetido | v2, todo desde caché | 8–10 s | **0** | 0 | 0 % |
| Manual págs. 6 y 12 | **Antes**: pdf2zh 1.9.11, flash-lite, 2 hilos | 113,5 s | 30 | **60 × 429** | **34 %** |
| Manual págs. 6 y 12 | **Después**: v2, gemini-3.5-flash, medium | sin terminar | 7 | cuota diaria agotada (20/día) | — |

\* Incluye la descarga del modelo de maquetación la primera vez.

**Cómo leerla:**
- El motor anterior **parecía** igual de rápido en el PDF sintético porque dejaba sin traducir
  cursivas y tablas: menos texto enviado, pero un resultado incompleto.
- **Llamadas a la API:** el motor nuevo agrupa varios párrafos por petición (7 frente a 9 en el
  sintético). En el manual real el motor anterior hizo 30 llamadas para 2 páginas y otras 60 fueron
  rechazadas con 429.
- **Caché:** repetir o reanudar una traducción no gasta peticiones (0 llamadas, 8–10 s).
- **Cancelación:** antes solo con Ctrl+C. Ahora un botón para el trabajo en **~1 s**, aunque haya
  peticiones en curso.
- `gemini-4-hydrogen` respondió ese día con latencias de 80–260 s por lote, una petición colgada y
  un 503. Es comportamiento del servicio, no del programa. Ahora la espera máxima por petición es
  configurable (120 s) y después se reintenta.

## Cuotas medidas (nivel gratuito del proyecto de la clave usada)

| Modelo | Límite diario |
|---|---|
| gemini-3.5-flash-lite | 500 peticiones/día |
| gemini-4-hydrogen | **20 peticiones/día** |
| gemini-3.5-flash (gasta la cuota de gemini-3.6-flash) | 20 peticiones/día |
| gemini-4-carbon | 0 (no incluido en el plan) |
| gemini-4-neon | 0 o agotado |

## Pendiente

- Prueba real de las páginas 6 y 12 con el motor definitivo y `gemini-4-hydrogen` + `medium`,
  cuando se renueve la cuota:
  ```bash
  .venv-linux/bin/python -m pylore pruebas/medicion/manual.pdf --paginas 6,12 --forzar
  TRADUCTOR_PRUEBA_REAL=1 .venv-linux/bin/python -m pytest tests/test_regresion_real.py
  ```
