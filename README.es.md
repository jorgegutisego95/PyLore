<p align="center">
  <img src="docs/images/portada.png" alt="PyLore — Traductor de manuales de rol a cualquier idioma" width="820">
</p>

<p align="center">
  <a href="https://github.com/jorgegutisego95/PyLore/actions/workflows/tests.yml"><img alt="Pruebas" src="https://github.com/jorgegutisego95/PyLore/actions/workflows/tests.yml/badge.svg"></a>
  <a href="https://github.com/jorgegutisego95/PyLore/releases/latest"><img alt="Última versión" src="https://img.shields.io/github/v/release/jorgegutisego95/PyLore?label=versi%C3%B3n"></a>
  <a href="LICENSE"><img alt="Licencia AGPL-3.0" src="https://img.shields.io/badge/licencia-AGPL--3.0-blue"></a>
  <img alt="Python 3.11–3.12" src="https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB">
  <img alt="Windows, Linux y macOS" src="https://img.shields.io/badge/plataformas-Windows%20%7C%20Linux%20%7C%20macOS-555">
  <a href="https://ko-fi.com/jorgegutisego95"><img alt="Invítame a un café en Ko-fi" src="https://img.shields.io/badge/Ko--fi-inv%C3%ADtame%20a%20un%20caf%C3%A9-FF5E5B?logo=ko-fi&logoColor=white"></a>
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>Español</strong>
</p>

**PyLore** traduce manuales de juegos de rol en PDF **de cualquier idioma a cualquier idioma** de forma **fiel y completa**: sin resumir ni omitir nada, conservando la maquetación, las tablas, las imágenes y la numeración de páginas. Tú eliges el idioma de destino y PyLore detecta solo el de origen. Funciona con tu propia clave de **Google Gemini**, **OpenAI (ChatGPT)** o **Anthropic (Claude)**, y se maneja desde una ventana sencilla, sin terminal.

---

## Índice

- [Características](#características)
- [Idiomas](#idiomas)
- [Capturas](#capturas)
- [Instalación](#instalación)
- [Primeros pasos](#primeros-pasos)
- [Cuotas y costes](#cuotas-y-costes)
- [Glosario](#glosario)
- [Línea de comandos](#línea-de-comandos)
- [Desarrollo](#desarrollo)
- [Cómo funciona](#cómo-funciona)
- [Privacidad y seguridad](#privacidad-y-seguridad)
- [Apoya PyLore](#apoya-pylore)
- [Licencia](#licencia)

## Características

- **De cualquier idioma a cualquier idioma.** Eliges el idioma de destino en **Traducir a** y el de origen se detecta automáticamente (o lo indicas tú).
- **Traducción fiel y completa.** Instrucciones estrictas para manuales de rol: se respetan los nombres propios, la notación de dados (`1d20`, `2d6+3`), las siglas de estadísticas y los números, con los matices de cada variante (por ejemplo, «vosotros» en el español de España).
- **Cursivas y tablas traducidas.** El motor [BabelDOC](https://github.com/funstory-ai/BabelDOC) reconstruye cada página y traduce también el texto en cursiva y el contenido de las tablas.
- **Tres proveedores de IA** con el SDK oficial de cada uno. El nivel de razonamiento es configurable y la lista de modelos se consulta en vivo a la API de cada proveedor.
- **A prueba de cuotas:**
  - **Modelos de respaldo:** si el principal agota su cuota, se sigue con el siguiente.
  - **Espera automática:** si se agotan todos, se continúa solo cuando la cuota se renueva.
  - **Traducción por tramos:** cada tramo de páginas terminado se guarda, así que nada se pierde ni se paga dos veces.
- **Vista previa comparativa** del original y la traducción, lado a lado, mientras se traduce, con buscador y zoom.
- **Corrige a mano sin gastar cuota:** en la vista previa, **✎ Corregir texto** muestra los párrafos de la página; pulsas uno, cambias su texto y PyLore lo recompone en su sitio (también en el bilingüe).
- **Libro electrónico (EPUB) y Markdown:** el texto traducido con ilustraciones, títulos, índice y tablas, para leerlo en el móvil o llevarlo a Obsidian o Foundry VTT.
- **Verificación de completitud:** detecta las páginas con texto sin traducir, truncadas o con marcadores sin resolver.
- **Cola de trabajos:**
  - Progreso por páginas, tiempo restante, pausar, reordenar, cancelar al instante y reintentar.
  - Estimación de peticiones antes de empezar.
- **Glosario editable** desde la interfaz, con términos por idioma de destino.
- **PDF escaneados:** OCR local (RapidOCR), sin enviar imágenes a internet. Solo se traducen las páginas de texto; el texto original se borra respetando el fondo de la página y la traducción se escribe encima, con el color de cada párrafo, sus negritas y letra con o sin remates según el original. Portadas, mapas e ilustraciones se dejan como están.
- **Respeta la tipografía:** la traducción usa la fuente del original (o la más parecida instalada en el equipo), a su tamaño, y conserva las negritas. Al añadir un PDF, PyLore comprueba si sus fuentes tienen todas las letras del idioma de destino; si alguna no las tiene (dejaría letras invisibles), lo avisa y te deja elegir la sustituta entre las fuentes completas del equipo, ordenadas de más a menos parecida y con una muestra de cada una. Si no eliges, usa la más parecida.
- **Retraducir lo seleccionado:** en la vista previa, selecciona el texto que no ha quedado bien y pulsa **Retraducir lo seleccionado**; puedes añadir indicaciones («la tabla no se ve bien porque…») y la página se vuelve a traducir siguiéndolas.
- **Claves en el llavero del sistema** (Credential Manager en Windows, GNOME Keyring o KWallet en Linux). Nunca se muestran ni se escriben en el registro.
- **Interfaz en español o en inglés**, con un selector arriba a la derecha (por defecto, el idioma del sistema).
- **Consumo bajo:** los párrafos se agrupan en el menor número de peticiones posible y el razonamiento es bajo, así los planes gratuitos dan para mucho más (10 páginas: de 71 a 18 peticiones).
- **Aplicación de escritorio** con ventana propia, instalador o versión portable para Windows y AppImage para Linux.
- **Se actualiza sola, sin perder nada:** avisa cuando hay una versión nueva y la instala con un clic (ver [Actualizar](#actualizar)).

## Idiomas

**Idioma de destino** (lo eliges en **Traducir a**):

| | | | |
|---|---|---|---|
| Español (España) | Español (Latinoamérica) | Inglés | Francés |
| Alemán | Italiano | Portugués (Portugal) | Portugués (Brasil) |
| Catalán | Gallego | Euskera | Neerlandés |
| Polaco | Ruso | Ucraniano | Japonés |
| Chino simplificado | Chino tradicional | Coreano | |

**Idioma de origen:** se detecta solo. Reconoce por su escritura el japonés, el chino, el coreano, el ruso, el ucraniano y el griego, y por su vocabulario el inglés, el francés, el alemán, el italiano, el portugués y el español. También puedes indicarlo a mano.

- Los PDF traducidos se guardan con el código del idioma en el nombre: `Manual-es.pdf`, `Manual-pt-br-bilingue.pdf`, `Manual-ja.pdf`…
- Para chino, japonés y coreano se usan automáticamente tipografías CJK.
- Los idiomas que se escriben de derecha a izquierda (árabe, hebreo…) aún no están disponibles porque el motor de maquetación no los compone bien.

## Capturas

| Traducir | Ajustes y proveedores |
|---|---|
| ![Pestaña Traducir](docs/images/traducir.png) | ![Ajustes](docs/images/ajustes.png) |

![Vista previa comparativa](docs/images/vista-previa.png)

## Instalación

### Windows
Dos opciones, las dos en la [última versión](https://github.com/jorgegutisego95/PyLore/releases/latest). La instalada guarda tus datos en tu carpeta de usuario; la portable, junto a `PyLore.exe`. Las claves van en el Administrador de credenciales de Windows y valen en ambas.

- **Instalador** (`PyLore-x.y.z-Windows-x64-Setup.exe`): ejecútalo. Se instala solo para tu usuario (no pide administrador) en `%LOCALAPPDATA%\Programs\PyLore`, añade PyLore al menú Inicio (y al escritorio si lo marcas) y se quita desde *Configuración → Aplicaciones*. Desinstalar conserva tus ajustes y traducciones. **Ajustes → Importar traducciones de la versión portable** copia los datos de la carpeta portable que elijas.
- **Portable** (`PyLore-x.y.z-Portable-Windows-x64.zip`): descomprímelo donde quieras y abre `PyLore.exe`, dentro de la carpeta `PyLore`. Los ajustes, el historial, el glosario y las traducciones se quedan en esa carpeta, así que puedes llevarla en una memoria USB. Si encuentra datos de la versión instalable o de una anterior, te ofrece traerlos (también desde **Ajustes → Migrar traducciones de la versión instalable o antiguas**). La carpeta tiene que permitir escribir; si no, PyLore usa tu carpeta de usuario.

PyLore aún no está firmado, así que Windows SmartScreen puede avisar la primera vez: **Más información → Ejecutar de todas formas**.

### Linux
1. Descarga `PyLore-x.y.z-x86_64.AppImage` de la [última versión](https://github.com/jorgegutisego95/PyLore/releases/latest).
2. Dale permiso de ejecución (*Propiedades → Permisos → Permitir ejecutar*, o `chmod +x PyLore-*.AppImage`).
3. Haz doble clic.

### macOS (Apple Silicon, macOS 14 o posterior)
1. Descarga `PyLore-x.y.z-macOS-arm64.zip` de la [última versión](https://github.com/jorgegutisego95/PyLore/releases/latest) y ábrelo: aparece `PyLore.app`.
2. Arrastra `PyLore.app` a *Aplicaciones*.
3. La primera vez, macOS la bloquea porque no está firmada con una cuenta de desarrollador de pago de Apple: ábrela una vez y después ve a *Ajustes del Sistema → Privacidad y seguridad* y pulsa **Abrir igualmente**. A partir de ahí se abre con normalidad.

> La primera vez, PyLore descarga sus modelos de maquetación y fuentes (~300 MB). Las siguientes veces arranca en unos segundos.

### Actualizar
Cada vez que abres PyLore y hay una versión nueva, aparece un aviso arriba con **Descargar ahora** y **Más adelante** (que lo oculta hasta la próxima vez; puedes desactivar el aviso en **Ajustes** o buscar tú en **Ayuda → Buscar actualizaciones**). La descarga muestra su progreso en esa misma banda y se comprueba con la suma SHA-256 publicada en GitHub. Al terminar, PyLore pregunta **¿Deseas actualizar ahora?**: con **Sí** se cierra, se instala y se vuelve a abrir; con **Más tarde**, se instala sola la próxima vez que abras PyLore. No hay que borrar nada ni volver a configurar: tus ajustes, claves, glosario, historial y traducciones se conservan.

- **Linux:** la AppImage nueva sustituye a la anterior con el mismo nombre (los accesos directos siguen valiendo). La carpeta de la AppImage tiene que permitir escribir.
- **macOS:** al cerrarse PyLore, la `PyLore.app` nueva ocupa el lugar de la anterior y se abre. La carpeta donde está (normalmente *Aplicaciones*) tiene que permitir escribir a tu usuario.
- **Windows:** la copia instalada descarga el instalador nuevo y lo pasa sola al cerrarse PyLore. Con la portable se abre una ventana de consola («PyLore se está actualizando, se abrirá en cuanto acabe la actualización») que espera a que PyLore se cierre, copia la versión nueva encima de la carpeta del programa (sin tocar los datos del modo portátil) y vuelve a abrirlo. Si la carpeta no permite escribir (por ejemplo, dentro de *Archivos de programa*), PyLore te lleva a la página de descarga.
- **Desde el código fuente:** avisa, pero se actualiza con `git pull`.

### Desde el código fuente
Necesitas [uv](https://docs.astral.sh/uv/). En **Linux** haz doble clic en `pylore.sh`; en **Windows**, en `pylore.bat`. La primera vez instalan Python 3.12 y las dependencias, y después abren la aplicación.

## Primeros pasos

1. Al abrir PyLore por primera vez aparece un **asistente**. Elige proveedor, pulsa **Abrir la página de claves**, crea una clave, pégala y pulsa **Comprobar y guardar**.
2. Arrastra uno o varios PDF a la ventana, o elige una carpeta.
3. Elige el idioma en **Traducir a**. El de origen déjalo en **Detectar automáticamente**.
4. ¿Quieres probar primero? Escribe las páginas en **Probar solo algunas páginas** (por ejemplo `1-2`) **antes** de añadir el PDF. Son las páginas del archivo PDF, no los números impresos. La tarjeta del trabajo dice si va a traducir «todas las páginas» o «solo las páginas…».
5. Pulsa **👁 Vista previa** para comparar mientras traduce.
6. Al terminar, **guarda** el PDF traducido o bilingüe y revisa la **verificación de completitud**.

| Proveedor | Dónde se crea la clave |
|---|---|
| Google Gemini | <https://aistudio.google.com/apikey> |
| OpenAI (ChatGPT) | <https://platform.openai.com/api-keys> |
| Anthropic (Claude) | <https://platform.claude.com/settings/keys> |

> La API de cada proveedor se factura **aparte** de sus suscripciones de chat (ChatGPT Plus, Claude Pro, Google AI Pro…).

## Cuotas y costes

- Cada trabajo muestra una **estimación de peticiones** antes de empezar.
- En **Ajustes → Si se agota la cuota** puedes ordenar **modelos de respaldo** (de cualquier proveedor) y elegir si PyLore **espera** a que se renueve la cuota o **se detiene**.
- Lo ya traducido se guarda en caché y por tramos: reintentar o reanudar no vuelve a gastar peticiones.
- Con claves del **nivel gratuito** de Gemini los límites diarios son muy bajos (por ejemplo, 20 peticiones al día en algunos modelos). Para manuales largos, activa la facturación del proyecto de Google Cloud al que pertenece tu clave.

## Glosario

En la pestaña **Glosario** defines equivalencias que la IA respetará siempre (`hit points → puntos de golpe`). Cada término indica a qué idioma de destino se aplica, así que puedes tener a la vez `hit points → puntos de golpe` (español) y `hit points → pontos de vida` (portugués de Brasil).

También se lee un `glossary.csv` colocado junto a tus PDF, con el formato `original;traducción;idioma`. La tercera columna es opcional; si falta, el término es para español.

```csv
hit points;puntos de golpe
hit points;pontos de vida;pt-BR
saving throw;jet de sauvegarde;fr
```

## Línea de comandos

```bash
python -m pylore                                  # abre la aplicación
python -m pylore manual.pdf --paginas 1-2         # prueba rápida (al español)
python -m pylore manual.pdf --destino pt-BR       # a portugués de Brasil
python -m pylore manuel.pdf --destino en          # de francés (detectado) a inglés
python -m pylore carpeta/ -r --salida mono        # carpeta completa
python -m pylore manual.pdf --modelo gemini-4-hydrogen --razonamiento medium
python -m pylore --help
```

## Desarrollo

```bash
uv venv --python 3.12 .venv-linux
uv pip install --python .venv-linux/bin/python -r requirements-dev.txt
.venv-linux/bin/python -m pytest                   # pruebas
.venv-linux/bin/python -m pylore --navegador       # interfaz en el navegador
```

- **Compilar:** `./pylore.sh build` en Linux o `pylore.bat build` en Windows, desde una terminal en la carpeta de PyLore. Borran los restos de compilaciones anteriores, pasan las pruebas y dejan en `dist/` solo los archivos finales: la AppImage o, en Windows, el `.zip` portable y el instalador (el instalador necesita [Inno Setup 6](https://jrsoftware.org/isdl.php); `--sin-instalador` lo omite). Por debajo usan `python packaging/build.py` (`--help` para ver las opciones).
- **Limpiar el equipo:** `./pylore.sh clean` en Linux o `pylore.bat clean` en Windows. Enseña lo que PyLore ha dejado (datos, caché del motor, entorno de Python, accesos directos y versiones antiguas) con su tamaño y pregunta grupo a grupo antes de borrar. Nunca toca tus PDF ni sus traducciones; las claves de API solo se quitan si lo pides. `--simular` enseña qué borraría sin borrar nada.
- **GitHub Actions** usa el mismo script para compilar la AppImage y el zip de Windows en cada etiqueta `v*` (ver [`.github/workflows`](.github/workflows)).
- **Prueba de regresión real** (gasta cuota): `TRADUCTOR_PRUEBA_REAL=1 pytest tests/test_regression.py`.
- Lee [CONTRIBUTING.md](CONTRIBUTING.md) antes de proponer cambios.

## Cómo funciona

```mermaid
flowchart LR
    UI[Ventana PyLore<br/>HTML + JS] -- HTTP local --> API[FastAPI<br/>127.0.0.1]
    API --> Cola[Cola de trabajos<br/>tramos · reanudación]
    Cola --> Motor[BabelDOC<br/>maquetación y composición]
    Motor --> Trad[Traductor LLM<br/>límite/min · reintentos · respaldo]
    Trad --> G[Gemini]
    Trad --> O[OpenAI]
    Trad --> A[Claude]
    Cola --> Ver[Verificación<br/>de completitud]
```

Más detalle en [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) y [docs/PROVIDERS.md](docs/PROVIDERS.md).

## Privacidad y seguridad

- El servidor solo escucha en `127.0.0.1` y rechaza peticiones de otras webs (comprobación de `Host` y cabecera anti-CSRF).
- Las claves se guardan en el llavero del sistema. Nunca se muestran en la interfaz ni en el registro.
- Los PDF se envían al proveedor de IA que elijas, solo el texto a traducir. El OCR es local.
- Para informar de un problema de seguridad, consulta [SECURITY.md](SECURITY.md).

## Apoya PyLore

PyLore es gratis y de código abierto, y lo desarrollo en mi tiempo libre. Si te ha ahorrado trabajo, puedes invitarme a un café en [Ko-fi](https://ko-fi.com/jorgegutisego95). También ayuda mucho darle una ⭐ al repositorio, avisar de errores o compartirlo con tu grupo de juego.

## Licencia

PyLore se distribuye bajo la **GNU Affero General Public License v3.0** ([LICENSE](LICENSE)), la licencia de BabelDOC, que se incluye en los ejecutables. Si distribuyes PyLore o una versión modificada, debes ofrecer también su código fuente.

PyLore no está afiliado a Google, OpenAI ni Anthropic. Úsalo solo con manuales que tengas derecho a traducir.
