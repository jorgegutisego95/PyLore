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
│   ├── pipeline.py       Orquesta BabelDOC por tramos, los pasos de PyLore, resultado final y verificación
│   ├── llm.py            Adaptador BabelDOC → proveedores (freno común, reintentos, respaldo,
│   │                     cancelación) y agrupador de lotes en una sola petición
│   ├── layout.py         Texto del PDF, palabras partidas y composición del PDF parcial/final
│   ├── dropcaps.py       Capitales decoradas
│   ├── tables.py         Tablas, índices, listas, leyendas y títulos en cintas: detección, celdas y restauración
│   ├── figures.py        Mapas, portadas, ilustraciones y números en círculo: su texto se deja como en el original
│   ├── iconos.py         Iconos dentro del texto: párrafos que compone PyLore con el icono en su marca ⟦n⟧
│   ├── lists.py          Listas numeradas que BabelDOC funde en un párrafo: una por línea otra vez
│   ├── rescue.py         Párrafos que BabelDOC dejó sin traducir: se traducen aparte y se escriben en su sitio
│   ├── scanned.py        Páginas escaneadas: OCR propio, traducción y página rehecha con su fondo (inpainting)
│   └── fonts.py          Fuentes del original (o equivalentes del sistema) y negritas de arranque en la traducción
├── providers/            Gemini, OpenAI y Anthropic (API key) con errores normalizados
├── credentials.py        Claves en el llavero del sistema (keyring) con reserva .env
├── config.py             Ajustes
├── migracion.py          Solo Windows: la portable migra los datos de la instalable y la instalable importa los de una portable.
├── system.py             Carpetas (portables o de usuario), migración de nombres antiguos y
│                         apertura de programas del sistema con el entorno limpio
├── pdftools.py           Utilidades de PDF, motor de OCR local (RapidOCR) y verificación de la traducción
├── corrections.py        Corregir a mano un párrafo desde la vista previa (sin gastar cuota) y rehacer
│                         su página del PDF bilingüe
├── updater.py            Actualizar desde la app: comprueba GitHub, descarga y verifica el SHA-256
│                         (queda pendiente en data/update/), e instala al aceptar o al arrancar (AppImage en
│                         Linux; en Windows, consola con un script que espera, copia con robocopy y reabre;
│                         en macOS, un script que cambia PyLore.app al cerrarse y la abre)
├── glossary.py, prompt.py  Glosario (por idioma de destino), términos del manual y reglas de traducción
├── i18n.py               Idiomas de destino y de la interfaz: tr() / N_() sobre resources/i18n/en.json
├── usage.py              Consumo por día y modelo, límite diario aprendido y previsión
├── epub.py               Exportación a libro electrónico
├── logs.py               Registro sin secretos
└── resources/            Glosario de ejemplo, icono y catálogo de traducciones

packaging/                Compilación (build.py, pylore.spec, appimage.sh; instalador de Windows pylore.iss; PyLore.app en macOS), limpieza (clean.py),
                          iconos (icons.py) y catálogo de textos (i18n_tool.py)
tests/                    Pruebas (pytest) y regression/ con el PDF de regresión
pylore.sh, pylore.bat     Lanzadores: abrir (sin argumentos), build y clean
```

Datos del usuario (`data/`): `settings.json`, `queue.json`, `history.json`, `usage.json` y
`jobs/<id>/` con los tramos (`chunk0000-mono.pdf`…), `partial.pdf` y la caché de capitales,
tablas, figuras e iconos (`dropcaps.*`, `tables.*`, `figures.*`, `icons*`). Las carpetas y archivos con los nombres
en español de las versiones anteriores (`datos/`, `trabajos/`, `ajustes.json`…) se renombran solos
al arrancar.

## Flujo de un trabajo

1. La interfaz añade un PDF a la cola (`/api/subir` o `/api/traducir-rutas`) con una estimación de peticiones.
2. El hilo trabajador lo toma y llama a `MotorBabelDOC.traducir()` con la carpeta del trabajo
   (`data/jobs/<id>`).
3. Las páginas se dividen en **tramos**. Cada tramo es una ejecución de BabelDOC con
   `only_include_translated_page=True`; su PDF se guarda y se recompone `partial.pdf`
   (vista previa). Al reanudar se saltan los tramos ya hechos. Antes de traducir se apartan las
   capitales, las tablas, el texto de mapas y portadas y los párrafos con iconos dentro de la línea
   (el icono se sustituye por una marca `⟦n⟧` que el modelo conserva; PyLore compone el párrafo y
   dibuja el icono donde cae la marca, o en su sitio original si se pierde), y se analizan las páginas escaneadas (OCR
   propio: BabelDOC nunca usa su modo OCR, que quitaba las negritas y ponía recuadros blancos). De cada
   línea escaneada se miden color y grosor, y comparándola con Noto Serif y Noto Sans se elige una letra
   para todo el documento. El OCR vuelve a leer a solas los renglones dudosos y, ampliados hasta el borde
   de su barra, los rótulos que solo había leído en parte. Los párrafos sin traducción en la respuesta se vuelven a pedir una vez y la
   verificación señala los que sigan faltando, porque un escaneado no tiene texto que comparar. Tras
   cada tramo se restauran, se separan las listas numeradas fundidas, se rescatan los párrafos que
   BabelDOC dejó sin traducir, se rehacen las páginas escaneadas y se aplican las fuentes del
   original.
4. `TraductorRolLLM` recibe los lotes de párrafos que prepara BabelDOC (en JSON) y los envía al
   modelo activo de la **cadena** (principal + respaldo):
   - Límite por minuto adaptativo y reintentos con espera creciente.
   - Si un modelo agota su cuota o falla su clave, pasa al siguiente.
5. Si se agotan todos, el trabajo queda en **«esperando cuota»** y se reanuda solo al renovarse.
6. Al terminar se compone el PDF final (numeración e índice originales) y el bilingüe, y se
   verifica la completitud.

## Decisiones

- **Fuentes**: el motor en Rust de BabelDOC solo acepta las fuentes que trae «perfiladas» (rechaza
  otras por su SHA-3), así que escribe siempre en Noto. PyLore reescribe después cada párrafo con la
  fuente que había en ese sitio del original, a su tamaño (crece hacia abajo si hay sitio). Antes de
  traducir, `fonts.planificar` fija **una fuente por familia del original para todo el documento**
  (`fonts_plan.json` en la carpeta del trabajo): la misma instalada en el equipo, la que eligió el
  usuario (`Ajustes.fuentes_elegidas`), la del PDF si dibuja todas las letras necesarias o la más
  parecida del sistema (comparando el dibujo de unas letras de muestra). Nunca se mezclan fuentes en
  un párrafo: si la elegida no cubre el texto, el párrafo se queda en Noto. Al añadir un PDF,
  `fonts.analizar` avisa de las fuentes incompletas para que el usuario elija.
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
