# Arquitectura de PyLore

```
pylore/
├── __main__.py, cli.py      Entrada: interfaz (sin argumentos) o línea de comandos
├── iniciar.py               Servidor local + ventana propia (pywebview/Qt) o navegador
├── web/                     FastAPI (servidor.py) e interfaz HTML/CSS/JS sin dependencias
├── trabajos.py              Cola: estados, pausa, reintentos, espera de cuota, historial
├── motor/
│   ├── babeldoc_motor.py    Orquesta BabelDOC por tramos, OCR, resultado final y verificación
│   ├── composicion.py       Compone el PDF parcial/final con las páginas traducidas
│   ├── traductor_llm.py     Adaptador BabelDOC → proveedores: ritmo, reintentos, respaldo, cancelación
│   └── agrupador.py         Junta los lotes de BabelDOC en una sola petición (menos peticiones y tokens)
├── proveedores/             Gemini, OpenAI y Anthropic (API key) con errores normalizados
├── credenciales.py          Claves en el llavero del sistema (keyring) con reserva .env
├── config.py, rutas.py      Ajustes y carpetas (portables o de usuario según instalación)
├── verificacion.py          Detección de texto sin traducir, truncado y marcadores sueltos
├── glosario.py, prompt.py   Glosario (por idioma de destino) y reglas de traducción
├── idiomas.py               Catálogo de idiomas de destino y nombres de origen
├── textos.py                Idioma de la interfaz: tr() / N_() sobre recursos/i18n/en.json
└── ocr.py, pdfutil.py       OCR local (RapidOCR) y utilidades de PDF
```

## Flujo de un trabajo

1. La interfaz añade un PDF a la cola (`/api/subir` o `/api/traducir-rutas`) con una estimación de peticiones.
2. El hilo trabajador lo toma y llama a `MotorBabelDOC.traducir()` con la carpeta del trabajo
   (`datos/trabajos/<id>`).
3. Las páginas se dividen en **tramos**. Cada tramo es una ejecución de BabelDOC con
   `only_include_translated_page=True`; su PDF se guarda y se recompone `parcial-es.pdf`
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
- **Sin inicio de sesión con suscripciones**: ver [PROVEEDORES.md](PROVEEDORES.md).
- **Lotes agrupados**: BabelDOC prepara lotes de 1-6 párrafos y cada uno lleva ~900 tokens de
  instrucciones; `AgrupadorLotes` junta los que llegan a la vez (hasta 8) en una petición. Si la
  conjunta falla por un error pasajero, reenvía los lotes por separado (no párrafo a párrafo).
- **Idioma de la interfaz**: el español es el texto original y la clave del catálogo. La interfaz
  traduce sola los textos fijos al entrar en pantalla (respeta `translate="no"` en nombres de
  archivo y rutas) y usa `t("… {n} …")` para los que llevan datos; el servidor usa `tr()` y marca
  con `N_()` los textos fijos que se guardan antes de mostrarse.
