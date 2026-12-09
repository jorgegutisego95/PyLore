# Arquitectura de PyLore

```
pylore/
├── __main__.py, cli.py   Entrada: interfaz (sin argumentos) o línea de comandos
├── launcher.py           Servidor local + ventana propia (pywebview/Qt) o navegador
├── web/
│   ├── server.py         API FastAPI
│   └── static/           Interfaz HTML/CSS/JS sin dependencias
├── jobs.py               Cola: estados, pausa, reintentos, espera de cuota, historial
├── engine/
│   ├── pipeline.py       Orquesta BabelDOC por tramos, OCR, resultado final y verificación
│   ├── llm.py            Adaptador BabelDOC → proveedores (freno común, reintentos, respaldo,
│   │                     cancelación) y agrupador de lotes en una sola petición
│   ├── layout.py         Texto del PDF, palabras partidas y composición del PDF parcial/final
│   ├── dropcaps.py       Capitales decoradas
│   └── tables.py         Tablas: detección, celdas y restauración
├── providers/            Gemini, OpenAI y Anthropic (API key) con errores normalizados
├── credentials.py        Claves en el llavero del sistema (keyring) con reserva .env
├── config.py             Ajustes
├── system.py             Carpetas (portables o de usuario), migración de nombres antiguos y
│                         apertura de programas del sistema con el entorno limpio
├── pdftools.py           Utilidades de PDF, OCR local (RapidOCR) y verificación de la traducción
├── glossary.py, prompt.py  Glosario (por idioma de destino), términos del manual y reglas de traducción
├── i18n.py               Idiomas de destino y de la interfaz: tr() / N_() sobre resources/i18n/en.json
├── usage.py              Consumo por día y modelo, límite diario aprendido y previsión
├── epub.py               Exportación a libro electrónico
├── logs.py               Registro sin secretos
└── resources/            Glosario de ejemplo, icono y catálogo de traducciones

packaging/                Compilación (build.py, pylore.spec, appimage.sh), limpieza (clean.py),
                          iconos (icons.py) y catálogo de textos (i18n_tool.py)
tests/                    Pruebas (pytest) y regression/ con el PDF de regresión
pylore.sh, pylore.bat     Lanzadores: abrir (sin argumentos), build y clean
```

Datos del usuario (`data/`): `settings.json`, `queue.json`, `history.json`, `usage.json` y
`jobs/<id>/` con los tramos (`chunk0000-mono.pdf`…), `partial.pdf` y la caché de capitales y
tablas. Las carpetas y archivos con los nombres en español de las versiones anteriores
(`datos/`, `trabajos/`, `ajustes.json`…) se renombran solos al arrancar.

## Flujo de un trabajo

1. La interfaz añade un PDF a la cola (`/api/subir` o `/api/traducir-rutas`) con una estimación de peticiones.
2. El hilo trabajador lo toma y llama a `MotorBabelDOC.traducir()` con la carpeta del trabajo
   (`data/jobs/<id>`).
3. Las páginas se dividen en **tramos**. Cada tramo es una ejecución de BabelDOC con
   `only_include_translated_page=True`; su PDF se guarda y se recompone `partial.pdf`
   (vista previa). Al reanudar se saltan los tramos ya hechos.
4. `TraductorRolLLM` recibe los lotes de párrafos que prepara BabelDOC (en JSON) y los envía al
   modelo activo de la **cadena** (principal + respaldo):
   - Límite por minuto adaptativo y reintentos con espera creciente.
   - Si un modelo agota su cuota o falla su clave, pasa al siguiente.
5. Si se agotan todos, el trabajo queda en **«esperando cuota»** y se reanuda solo al renovarse.
6. Al terminar se compone el PDF final (numeración e índice originales) y el bilingüe, y se
   verifica la completitud.

## Decisiones

- **BabelDOC 0.7.1 directo** (sin pdf2zh): traduce cursivas y tablas, permite un traductor propio
  y agrupa párrafos por petición (menos llamadas que pdf2zh 1.x).
- **Servidor local + ventana web** en lugar de un toolkit nativo: una sola interfaz para Windows,
  Linux y navegador, fácil de probar y de empaquetar.
- **Sin inicio de sesión con suscripciones**: ver [PROVIDERS.md](PROVIDERS.md).
- **Lotes agrupados**: BabelDOC prepara lotes de 1-6 párrafos y cada uno lleva ~900 tokens de
  instrucciones; `AgrupadorLotes` junta los que llegan a la vez (hasta 8) en una petición. Si la
  conjunta falla por un error pasajero, reenvía los lotes por separado (no párrafo a párrafo).
- **Idioma de la interfaz**: el español es el texto original y la clave del catálogo. La interfaz
  traduce sola los textos fijos al entrar en pantalla (respeta `translate="no"` en nombres de
  archivo y rutas) y usa `t("… {n} …")` para los que llevan datos; el servidor usa `tr()` y marca
  con `N_()` los textos fijos que se guardan antes de mostrarse.
