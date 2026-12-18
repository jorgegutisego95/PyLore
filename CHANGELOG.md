# Registro de cambios

PyLore aún no tiene una versión definitiva: a partir de aquí se numera 0.x. Las versiones publicadas
antes como 2.x se retiran de GitHub.

## [Sin publicar]

### Añadido
- **Las retraducciones cuelgan de su PDF en la cola:** cada página que retraduces aparece como un sub-item bajo
  la tarjeta del PDF (con su estado, su progreso y «Cancelar» o «Quitar») en vez de una tarjeta suelta.
- **Botón «Cambiar al modelo de respaldo»:** junto a «Cancelar» aparece cuando el modelo lleva más de un minuto
  sin contestar (saturado o con fallos) y pasa ya al modelo de respaldo de Ajustes. Si no hay ninguno
  configurado, avisa de que hay que añadirlo en Ajustes.
- **Edición manual más completa en la vista previa:** al corregir un párrafo se puede cambiar también la letra
  (con o sin remates), el tamaño, el color, la alineación, la negrita y la cursiva. Debajo del texto se ve
  cómo quedará el párrafo, compuesto con el mismo código con el que se guarda, así que lo que ves es lo que
  sale. Si el tamaño elegido no cabe, lo dice en vez de reducirlo a escondidas.
- **Saltos de línea y tamaño por selección al corregir un párrafo:** Intro inserta un salto de línea (Ctrl+Intro
  guarda) y el nuevo campo «Tamaño de la selección» cambia la letra solo del texto seleccionado.
- **Más información mientras traduce:** antes de empezar los tramos la tarjeta dice «Preparando el documento»
  y qué está buscando (letras capitales, tablas, mapas e ilustraciones, párrafos con iconos), en lugar de
  quedarse con el mensaje del OCR; y las páginas escaneadas cuentan «Rehaciendo las páginas escaneadas: 3 de 12».
  El aviso de cada etapa también sale traducido en la interfaz en inglés.

### Cambiado
- **Menos espera antes de cambiar de modelo:** tras 6 fallos seguidos (unos 4 minutos, antes 10) PyLore pasa al
  siguiente modelo de la cadena y lo explica en el aviso («el modelo X no ha respondido tras varios intentos
  seguidos; se continúa con Y»). Los demás fallos reintentables también cambian de modelo al agotar sus 6 intentos.

### Corregido
- **Tablas sin líneas con varias columnas (p. ej. la tabla de restaurativos de Lankhmar):** se reconocen como una
  tabla entera; antes cada columna se tomaba por una lista aparte y la primera se fundía en un solo párrafo.
- **Listas numeradas:** los pasos separados volvían a unirse en un párrafo corrido al aplicar las fuentes del original.
- **Corregir un párrafo ya no rompe los demás:** en los textos justificados, el PDF guarda cada palabra como una
  línea suelta y PyLore los tomaba por párrafos distintos; al corregir uno se mezclaban o desaparecían otros.
  Ahora cada párrafo se reconoce entero.
- **Portable de Windows:** la marca `portable.txt` va ahora dentro de `_internal`, donde no se borra por
  error (junto al ejecutable, quien la quitaba veía sus traducciones «desaparecer»). Las portables de la 0.7.0
  siguen funcionando con su marca de siempre.
- **PDF escaneados, más rótulos traducidos:** los títulos de adorno que el OCR leía a trozos o con poca
  confianza («DYSON SWARM») se vuelven a leer a solas y se traducen; una palabra que el OCR se salta entre dos
  etiquetas apiladas («MOVE» / «ACTION» / «Page 11») se busca en el hueco y se traduce con ellas.
- **PDF escaneados, composición:** el texto de una etiqueta ya no crece sobre la de al lado aunque sus cajas
  reconocidas se pisen un poco («CENTRO» sobre «CENTROS»), y un nombre repetido que el OCR saca de un dibujo
  («SOLAR SOLAR» en los lomos de unos sobres) no se vuelve a escribir encima.

## [0.7.0] — 2026-12-17

### Corregido
- **La traducción parecía colgada** en los pasos que PyLore hace por su cuenta (páginas escaneadas, tablas,
  iconos, repaso…): la pantalla se quedaba en el último paso del motor. Ahora dice qué está haciendo, cuánto
  lleva esperando a la IA y cuándo reintenta si el servicio no responde. El OCR cuenta las páginas.
- El aviso de cambio de modelo (cuota agotada o servicio saturado) salía dos veces.
- **PDF escaneados con páginas sin traducir que se daban por buenas:** si la respuesta de la IA no trae algún
  párrafo, se pide otra vez y se guarda la respuesta; lo que siga faltando sale en la verificación.
- **PDF escaneados, maquetación:** cada párrafo conserva su color (antes había uno para toda la página y a veces
  no se leía), se respetan las negritas y la letra sin remates, los números de iconos e índices se quedan donde
  estaban, los rótulos dibujados leídos a medias, los letreros en perspectiva y las referencias «Pg 11» no se
  tocan, lo que la IA devuelve igual (nombres propios) conserva su imagen y el texto no se sale de su bocadillo o
  recuadro. El texto que rodeaba un icono o un dibujo lo sigue rodeando y la sigla «AI» leída como «Al»
  se traduce («IA»).
- **PDF escaneados, más texto traducido:** los títulos dentro de una barra ya no se toman por leídos a medias
  y los que de verdad lo están se vuelven a leer enteros; también se traducen las páginas de componentes o
  iconos (mucha etiqueta suelta), los avisos a toda página y los renglones que el OCR había leído mal. Las
  flechas de un icono no se mezclan con la frase y el texto no crece encima de un dibujo estrecho.
- Lo que el OCR saca de un dibujo (rótulos en vertical, palabras repetidas, caracteres chinos sueltos) ya no
  se reescribe encima de la imagen, y los titulares en mayúsculas se piden traducidos.
- El PDF traducido de un escaneado pesaba mucho más que el original.
- **El glosario no se aplicaba** a las tablas, los párrafos con iconos, las páginas escaneadas ni el repaso de
  párrafos sin traducir: un mismo término podía salir de varias formas.

### Añadido
- **Instalador para Windows** (`PyLore-x.y.z-Windows-x64-Setup.exe`): se instala para tu usuario sin pedir
  administrador, aparece en el menú Inicio y se quita desde Windows conservando ajustes y traducciones. Se
  actualiza solo, como la otra versión.

- **Migrar a la versión portable:** si encuentra datos de la versión instalable o de una anterior, pregunta si
  quieres traerlos («Comprobar en cada inicio» decide si vuelve a preguntar). También hay un botón en
  **Ajustes**. Se copia todo antes de borrar nada y ningún PDF se sobrescribe.
- **Importar en la versión instalada:** el botón **Importar traducciones de la versión portable** (en
  **Ajustes**) copia los datos de la carpeta portable que elijas, sin tocarla.

### Cambiado
- El zip de Windows pasa a llamarse **portable** (`PyLore-x.y.z-Portable-Windows-x64.zip`) y ahora lo es de
  verdad: guarda ajustes, historial, glosario y traducciones en su propia carpeta. Las copias que ya tengas se
  siguen actualizando y, al abrirse, te ofrecen traer sus datos.

## [0.6.3] — 2026-12-17

### Corregido
- **La traducción se quedaba parada sin avisar** en manuales con una página dibujada con decenas de
  miles de trazos (un mapa o una textura, como en varios módulos de DCC): la búsqueda de iconos
  comparaba cada trazo con todos los demás y no terminaba. Ahora esa página se prepara en segundos y
  los iconos que se encuentran son exactamente los mismos.
- **«Ha ocurrido un error inesperado» con el servicio de IA saturado:** si la saturación, la cuota
  agotada o una clave no válida llegaban mientras PyLore traducía aparte tablas, iconos, capitales,
  páginas escaneadas o marcadores, el trabajo acababa en error. Ahora se pausa y sigue solo (saturación
  y cuota) o explica qué ha pasado, igual que en el resto de la traducción.

## [0.6.2] — 2026-12-16

La 0.6.1 no llegó a publicarse (GitHub no encontró un Mac libre para compilarla): todo lo suyo va en esta.

### Corregido
- **Windows: no salía la ventana de elegir fuente** y el texto acababa en Noto o Segoe UI. Una
  fuente instalada que no se puede incrustar en un PDF cortaba la búsqueda de fuentes parecidas;
  ahora se descarta y la búsqueda sigue con las demás.
- **Párrafos con iconos que desaparecían** (en Windows, sin plan de fuentes): si su letra no se
  puede escribir, el párrafo se compone con la letra de reserva en vez de quedar en blanco.
- **«Modi cador», «di cultad»:** el traductor copiaba la ligadura «ﬁ» del original, que la letra
  del libro no tiene. Ahora se escriben las dos letras por separado.
- **Párrafos que se pisaban** (pág. 4 de *Ruins*): al volver a su tamaño, un párrafo podía crecer
  encima del hueco de una tabla o de un párrafo con iconos que se escribe después.
- **Índices con intervalos de páginas** («Preparación … 18-19») y con apartados sin número («Juego en
  solitario», «Componentes»): ahora se reconocen como índice, cada entrada en su línea con sus puntos
  guía, y el apartado con su letra y tamaño, en vez de juntarse en un párrafo.
- **Pies de ilustración que salían unidos** («1 tablero de mapa… 3 tableros de jugador…», los
  rótulos bajo los códigos QR): cada pie se traduce por separado y se escribe centrado bajo su
  ilustración, sin invadir la de al lado.
- **Listas con su título encima** («70 fichas (ver página 21…):» y debajo «3 × Aturdimiento…»): el
  título ya no impide reconocer la lista, que se traduce línea a línea sin solaparse.
- **Vista previa más rápida y sin saltos:** el zoom amplía al momento la página que ya se ve y
  la cambia por la nítida en cuanto está lista, sin quedarse en blanco; solo se piden las páginas
  cercanas. Las páginas llegan en JPEG (unas siete veces menos que antes) y el PDF no se vuelve a
  abrir en cada página: cargar tarda casi la mitad.
- **Vista previa que podía cerrar PyLore:** las páginas se dibujaban en paralelo con una librería
  que no lo admite. Ahora se dibujan de una en una.
- **Cierres de golpe sin pista** (vista previa): si PyLore se cierra por un fallo interno, deja en
  `crash.log` en qué estaba, y el paquete de diagnóstico lo incluye.

## [0.6.0] — 2026-12-16

### macOS
- **Versión para Mac con Apple Silicon** (macOS 14 o posterior): `PyLore-x.y.z-macOS-arm64.zip`
  con `PyLore.app`. Se compila y se prueba en GitHub igual que las de Windows y Linux, y se actualiza
  desde la propia aplicación. No está firmada con una cuenta de pago de Apple: la primera vez hay que
  abrirla desde *Ajustes del Sistema → Privacidad y seguridad → Abrir igualmente*.

### Maquetación
- **Índices:** cuando los números de página no acababan exactamente en el mismo punto («…4»,
  «…11», «…102»), el índice se partía: la mitad de las entradas salía sin puntos guía, con letra más
  pequeña y con restos del original encima. Ahora se reconoce entero.
- **Índices y tablas con la letra del original:** se escriben con la fuente del libro (o la más
  parecida del equipo) en lugar de Noto, y los puntos guía conservan su estilo («. . .» o «...»).
- El repaso de párrafos sin traducir ya no reescribe tablas ni índices que PyLore ha compuesto
  (podía taparlos).
- **La letra ya no se encoge sin motivo:** BabelDOC reducía los párrafos (hasta un 70 %) para que
  cupieran en el hueco del original aunque hubiera sitio libre debajo. Ahora vuelven al tamaño del
  original y crecen hacia abajo; solo se reducen si de verdad no caben.
- **Leyendas con números en círculo («① Zona de descarte / Aquí el jugador…»):** se tomaban por
  tablas (41 zonas en el manual del tester), con la letra encogida, en Noto Serif y con el título
  pegado al texto («Zona de descarteAquí…»). Ahora el número se queda en su círculo como en el
  original (también los de dos cifras, que van en la misma línea que el título), el título va en su
  línea y la descripción debajo, a su tamaño: si la traducción es más larga, crece hacia el hueco
  libre de debajo en lugar de encogerse.
- **Listas que no lo eran:** encabezados entre párrafos («Aumentar la dificultad») o un trozo que
  empezaba a media frase se tomaban por una lista; el encabezado anterior se quedaba solo y se
  fundía con su párrafo («…(Modo solitario)El jugador puede…»). Las listas de verdad tienen todas sus
  líneas del mismo tamaño (salvo un título al principio) y no empiezan a media frase.
- **Títulos en cintas:** un título de una línea («Lista de componentes») ya no se parte en dos y se
  sale de su cinta por debajo; y dos títulos seguidos en cintas distintas («Cooperativo | Zonas de
  juego») se traducen y colocan cada uno en la suya.
- **Rótulos centrados** («39 cartas de evento») siguen centrados, y una palabra que no cabe de ancho
  ya no se corta por el borde.
- **Texto oculto en el original** (marcos tapados por las cartas, del color del fondo) ya no aparece
  encima al reescribir con la fuente del original.
- **Traducciones escritas encima de otras:** al reponer un mapa o un número en círculo se colaba,
  invisible, el texto de toda la página original; el repaso final lo tomaba por párrafos sin traducir
  y escribía su traducción encima de lo ya traducido. Ahora solo se repone el texto de esa zona.
- Un elemento de lista ya no se estrecha por un icono que va dentro de su frase (solo por una
  ilustración que tenga a la derecha).
- **PDF más ligeros en páginas con muchas leyendas o mapas:** cada zona que se deja como en el
  original llevaba, invisibles, todas las imágenes de la página (en el manual del tester, hasta casi
  6000 en una sola página). Ahora solo lleva lo suyo: la página se ve igual, pesa menos y se abre antes.
- Páginas que perdían su fondo o algún dibujo al dejar varias zonas como en el original (en el manual
  del tester, la mitad izquierda de la página 42-43 salía sin su textura oscura).
- Leyendas con letra diminuta o con el título cortado cuando la textura del fondo empezaba a su derecha
  (se tomaba por una ilustración y estrechaba el título al ancho del texto original).
- **Iconos que tapaban el texto:** los iconos pequeños dentro de una frase («al llegar a ciertos
  puntos (✋) en el marcador…») se quedaban en su sitio mientras la traducción se recolocaba, y
  acababan encima de otras palabras. Ahora el icono viaja dentro de la frase y se dibuja donde cae
  en la traducción, también en las listas y leyendas. Si no se puede saber dónde va, se deja donde
  estaba.
- **Páginas de reglas tomadas por mapas:** se analizaban después de quitarles el texto de las tablas,
  y quedaban con títulos en inglés, trozos de palabras sueltos y la página original pegada decenas
  de veces. Ahora se analiza el original.

### Fuentes
- **Letras invisibles (á, é, ñ, j, «fi»…):** la fuente que trae el PDF suele tener solo las letras
  del texto original; algunas figuraban pero sin dibujo y no se detectaba. Ahora se comprueba que
  cada letra se dibuje de verdad.
- **Aviso de fuentes incompletas:** al añadir un PDF se analizan sus fuentes. Si alguna no tiene
  todas las letras del idioma de destino, la tarjeta lo avisa y **Elegir sustitutas** muestra, para
  cada una, las fuentes completas del equipo ordenadas por parecido, con una muestra y el texto
  original al lado (o un archivo .ttf/.otf tuyo). Si no eliges, se usa la más parecida. La elección
  se recuerda. Nunca se mezclan dos fuentes en un mismo párrafo, y si la fuente original está
  instalada se usa sin preguntar.
- **Negritas que salían finas:** en Linux reciente, archivos como «Ubuntu-B.ttf» son en realidad la
  fuente variable de la familia, que solo se dibuja en normal, y fuentes que dicen «Regular» por
  dentro se tomaban todas como normales. Ahora el estilo sale del nombre del archivo, una fuente
  variable solo cuenta como su estilo normal, y la sustituta elegida por defecto es la más parecida
  que tenga los estilos que usa el libro (negrita, cursiva).
- **Myriad Condensed en lugar de Myriad:** las variantes estrechas o finas («Condensed», «Narrow»,
  «Light») ya no cuentan como la misma familia.

### Revisión
- **Retraducir lo seleccionado:** en la vista previa, al seleccionar texto aparecen **Copiar** y
  **Retraducir lo seleccionado**. Puedes añadir indicaciones («la tabla no se ve bien porque…») y
  la página se vuelve a traducir teniéndolas en cuenta.
- El botón «Términos» pasa a llamarse **Autocompletar glosario**.

### Cola
- **Selector de páginas:** con la casilla desmarcada, el campo seguía mostrando el último rango
  (p. ej. «10-20») y se traducía el documento entero. Ahora lo que se ve es lo que se envía: escribir
  un rango marca la casilla, y la tarjeta dice «todas las páginas» o «solo las páginas…».
- Un PDF **pendiente de confirmar** ya no empieza a traducirse solo (gastando cuota) al cerrar y
  volver a abrir PyLore.
- **Nada se traduce solo al abrir PyLore:** lo que quedó a medias, en cola o esperando cuota aparece
  «En pausa» y sigue donde iba al pulsar **▶ Seguir**.
- **Cerrar o actualizar ya no cancela lo que se está traduciendo:** antes el trabajo pasaba al
  historial como «cancelado» y desaparecía de la lista. Ahora se queda en la lista, en pausa, con lo
  ya traducido.
- Al cerrar con traducciones en marcha, la confirmación sale **una sola vez** (antes salía dos).

### Actualizaciones
- **«Sí, actualizar» es inmediato en Windows y macOS:** la versión nueva se descomprime durante la
  descarga (en la misma barra de progreso) y solo entonces se pregunta «¿Deseas actualizar ahora?».
  Antes se descomprimía al pulsar «Sí» (unos 430 MB en Windows): el botón se quedaba bloqueado un
  rato y daba tiempo a pulsar «Más tarde».

## [0.5.1] — 2026-12-16
Versión de mantenimiento sin cambios visibles: sirve para probar la actualización desde la 0.5.0
(sobre todo en Windows, cuyo actualizador se rehízo en la 0.5.0).

## [0.5.0] — 2026-12-14
Arreglos del tercer informe del tester.

### Actualizaciones
- **El actualizador de Windows no hacía nada** (se abría una consola, se cerraba PyLore y no se
  instalaba): la espera usaba `timeout`, que falla sin consola, así que el script no esperaba a que
  PyLore se cerrase y abría la versión vieja; además, el `PyLore.exe` nuevo heredaba las variables
  internas de PyInstaller del viejo. Ahora la consola es visible («PyLore se está actualizando, se
  abrirá en cuanto acabe la actualización»), espera de verdad, copia con reintentos y abre la versión
  nueva con el entorno limpio.
- **Flujo nuevo:** aviso con «Descargar ahora» o «Más adelante» (que lo oculta hasta el próximo
  arranque) → descarga con su progreso en la banda superior → «¿Deseas actualizar ahora?» con «Sí» o
  «Más tarde». Con «Más tarde» la descarga queda guardada y se instala sola al abrir PyLore la próxima
  vez, antes de que se abra la ventana.
- **Más seguro** (revisión de seguridad independiente): solo se sincroniza borrando la carpeta
  `_internal` del programa; lo demás se copia sin borrar nada, así que los PDF o traducciones que
  alguien guarde junto a `PyLore.exe` ya no se pueden perder. Las rutas ya no se escriben dentro del
  script (un «%» en el nombre de una carpeta las cambiaba), los programas del sistema se llaman con
  su ruta completa, las redirecciones de la descarga solo pueden ir a GitHub y, si PyLore no se cierra
  a tiempo, no se copia nada.

### PDF escaneados (OCR)
- **Las negritas y cursivas desaparecían de todo el documento** y la traducción salía en **recuadros
  blancos** cuando el trabajo usaba OCR: PyLore activaba para todo el PDF el modo OCR de BabelDOC, que
  hace las dos cosas. Ahora BabelDOC nunca usa ese modo; PyLore hace su propio OCR solo en las páginas
  escaneadas de verdad, borra el texto original de la imagen rellenando con el fondo que lo rodea y
  escribe la traducción encima, del color del texto original.
- **Portadas, mapas e ilustraciones ya no se traducen** con OCR (salían rótulos inventados y rotos,
  también en los mapas girados): solo se traducen las páginas que el OCR reconoce como texto corrido.

### Tipografía
- **La traducción usa la fuente del original:** para cada párrafo, la que había en ese sitio del
  original (la propia del PDF si tiene todas las letras; si no, la misma instalada en el equipo o una
  equivalente: Book Antiqua → Palatino Linotype o P052, Times → Times New Roman o Liberation Serif…).
  Si no hay ninguna parecida, se queda en Noto.
- **Negritas:** se detectan también las letras gruesas que el PDF no marca como negrita (la Cooper
  Black de *Crypt of the Devil Lich*, por el grosor de su trazo) y, si la traducción perdió el
  arranque en negrita de un párrafo («Lobo monstruoso:», «Área 1-1d – …:»), se le devuelve.
- Ya no se pegan palabras al cambiar de estilo entre líneas («fromholy smite»).

## [0.4.2] — 2026-12-13
Arreglos del segundo informe del tester.

### Arreglos
- **Corregir un párrafo parecía no guardar el cambio:** al cerrar y volver a abrir la vista previa, el
  navegador enseñaba la imagen vieja de la página. Ahora pide la nueva en cuanto cambia el PDF. Si el
  PDF está abierto en otro programa que lo bloquea (Acrobat, en Windows), se reintenta unos segundos y
  se explica qué pasa en lugar de un error genérico.
- **El PDF ya no engorda al retraducir páginas ni al corregir:** cada página nueva traía su propia copia
  de imágenes y fuentes (un PDF de 30 MB acababa en 300). Ahora los objetos repetidos se guardan una
  sola vez: los PDF traducidos ocupan bastante menos desde el principio (60 MB → 15 MB en una prueba).
- **OCR de PDF escaneados:** en el programa compilado faltaban los modelos del OCR y no se podían
  descargar (la AppImage es de solo lectura; en Windows, según la carpeta). Ahora van dentro del
  programa y, si faltaran, se descargan en la carpeta de datos. Un fallo del OCR se explica en lugar de
  dar un error genérico. Además, las líneas reconocidas se juntan mejor en párrafos (antes se traducía
  cada línea suelta).
- **Mapas, portadas e ilustraciones:** su texto (rótulos de un mapa, el título de la portada) se deja
  como en el original. Antes se traducía y quedaba descolocado. Solo se aplica a la portada y a páginas
  que son casi todo imagen con rótulos cortos; el texto normal sobre un fondo se sigue traduciendo.
- **Negritas:** instrucción más clara al modelo para que conserve las marcas de negrita y cursiva, y
  letras como «Black», «Heavy», «Semibold» o «Demi» se reconocen como negrita al recomponer. Las
  traducciones que pierden las marcas quedan anotadas en el registro, para medir cuántas son.

## [0.4.1] — 2026-12-11
Versión de mantenimiento, sin cambios visibles: sirve para probar el aviso de actualización y la
actualización sin reinstalar desde la 0.4.0.
- Código revisado con ruff sin avisos (variables con nombre claro, `zip()` explícito).

## [0.4.0] — 2026-12-11
### Novedades
- **Actualizaciones sin reinstalar:** PyLore avisa cuando hay una versión nueva (ajuste para desactivarlo
  y botón «Buscar actualizaciones» en Ayuda), la descarga, comprueba su SHA-256 con el
  `SHA256SUMS.txt` que ahora publica cada versión y la instala: en Linux sustituye la AppImage en su
  sitio; en Windows un script copia la versión nueva al cerrar (sin tocar los datos del modo
  portátil) y la vuelve a abrir. Los ajustes, claves, glosario e historial se conservan.
- **Corregir párrafos en la vista previa** sin gastar cuota: «✎ Corregir texto» enmarca los párrafos
  de la página; al pulsar uno se edita (con cursivas y negritas) y PyLore lo recompone en su sitio
  con la misma letra, aprovechando el hueco de debajo o reduciendo un poco la letra si hace falta.
  La página del bilingüe se rehace con el original y la página corregida.
- **Exportar a Markdown** (zip con el `.md` y sus imágenes) para Obsidian, Foundry VTT o cualquier
  editor: títulos, tablas, cursivas, negritas e ilustraciones.
- **Términos que encuentra el motor:** con «Extraer terminología» activado, la terminología que
  BabelDOC extrae y traduce se ofrece al glosario (primera en «🔎 Términos», ya traducida y sin gastar
  más peticiones).
- **Revisar las páginas marcadas:** botón «⚠ Revisar N páginas» que abre la vista previa en la primera;
  el selector de páginas las señala y en la verificación cada número de página lleva a ella.
- **PDF bilingüe en páginas alternas** y con la traducción delante, a elegir.
- **Retraducir una página con otro modelo:** «↻ Retraducir esta página» deja elegir el modelo (de
  cualquier proveedor con clave) y el nivel de razonamiento solo para esa página; la cadena de
  Ajustes queda detrás como respaldo.
- **Párrafos que el motor dejaba sin traducir** (texto dentro de ilustraciones, hojas para los
  jugadores…) se detectan al terminar cada tramo, se traducen en una sola petición y se escriben en
  su sitio. Las líneas sueltas seguidas se juntan en un párrafo; una entrada en negrita abre otro.

### Maquetación (informe del tester con *Emirikol Was Framed!*)
- **El PDF bilingüe lleva los mismos arreglos que el traducido.** Antes salía tal cual de BabelDOC:
  sin el guion de las palabras partidas («este e / ncuentro»), con la capital decorativa y el texto a
  su lado diminutos y sin las tablas por celdas. Ahora PyLore lo monta al final con el original y el
  traducido ya reparado (también en páginas alternas), y BabelDOC ya no genera el suyo.
- **Listas numeradas** («1: Cristal… 2: Mármol… 3: …») que BabelDOC fundía en un párrafo: si en el
  original cada número empezaba línea, se vuelven a escribir una por línea con sangría francesa (con
  el hueco de debajo o un poco menos de letra; si no caben, se quedan como estaban).
- **Títulos con mayúsculas al azar** («El gamBIto InIcIal», «DEnTro dE LA shIftIng towEr»): ciertas
  letras de versalitas guardan unas letras en mayúscula y otras en minúscula, y el modelo copiaba el
  patrón. Esos textos salen ahora en mayúsculas, como se ven en el original.
- **Guiones de partir palabras copiados** del original («an- ticipando», «es- condido») se quitan.
- **Siglas de las ediciones en español**, iguales en todo el documento y también en el texto corrido
  (antes alternaban DC y CD, gp y po): CA, CD, DG, pg, PX, Ini, Atq, Mov, TS, Fort, Ref, Vol, FUE, DES,
  CON, INT, SAB, CAR, po, pp, pc, ppt. En otros idiomas, las de sus ediciones si están asentadas.
- **Reglas de coherencia** para el modelo: los nombres hechos de palabras corrientes se traducen
  siempre igual («Shifting Tower» → «Torre Cambiante», «Captain Rhak», conjuros como *magic
  missile*), igual que el nombre de la criatura que abre un bloque de estadísticas y las palabras
  completas como *Strength*.
- **Texto girado** (hojas apaisadas para los jugadores, como las fichas de gólems de *Emirikol*):
  BabelDOC lo dejaba en inglés. Ahora se detecta, se traduce y se escribe girado igual, en su sitio.

### Interfaz
- **Tarjeta terminada más sencilla:** «📖 Abrir traducción», «⚠ Revisar…» y «👁 Vista previa» a la vista;
  guardar, EPUB, Markdown, abrir carpeta, términos y verificación en el menú «Más ▾».
- **Opciones avanzadas plegadas** en «Más opciones» (idioma del original, qué obtener, diseño del
  bilingüe, glosario y OCR), con un resumen de lo que se ha cambiado.
- **Historial como biblioteca:** fichas con la portada de cada manual, buscables también por idioma.
- **Cuota:** si aún no se conoce el límite diario del modelo, la estimación dice cuántas peticiones
  llevas hoy con él (sin suponer ningún límite).
- **Accesibilidad:** contraste suficiente en modo oscuro (los botones principales tenían 2,95:1),
  pestañas navegables con flechas, Inicio y Fin, diálogos y barras de progreso con nombre, foco
  visible en todo lo interactivo y sin animaciones si el sistema pide menos movimiento.

### EPUB
- **Ilustraciones** en su sitio (sin los adornos que se repiten en todas las páginas, los fondos ni
  las viñetas diminutas), en RGB y con su transparencia; las muy grandes se reducen.
- **Portada** (la cubierta del PDF), que los lectores muestran en su biblioteca.
- **Orden de lectura por columnas** y párrafos que siguen en la otra columna o en la página
  siguiente unidos en uno; la capital decorativa vuelve a su párrafo.
- **Títulos en niveles** (capítulo, sección, apartado): el índice es jerárquico y cada capítulo es
  un archivo, así que el lector pasa de capítulo en capítulo.
- **Tablas de verdad** (`<table>`) con las mismas celdas que PyLore traduce en el PDF; antes salían
  como párrafos sueltos.
- Solo las páginas traducidas (si se tradujo un rango); fuera las cabeceras y pies repetidos y los
  puntos guía de los índices. Los números de página del PDF quedan como marcas invisibles: el lector
  puede saltar a «la página 30 del manual».
- Validado con las reglas de epubcheck que no necesitan Java (manifiesto, spine, enlaces, anclas,
  tipos de archivo, XML bien formado) en las pruebas automáticas.

### Arreglos
- El aviso «La primera vez descarga ~300 MB de modelos» ya no se queda en la tarjeta durante toda
  la traducción.
- «Guardar como» en la ventana propia ofrecía el filtro de PDF al guardar el zip de diagnóstico.
- «Retraducir página» con un bilingüe en páginas alternas.
- Índices del EPUB sin el número de página pegado al título («Nehwon.3») ni dos entradas en una.

## [0.3.0] — 2026-12-11
### Maquetación
- **Tablas sin filetes** (tablas de tirada como la 4-3 o la 5-2 de Lankhmar): se detectan por su
  columna de tiradas («1», «2-11», «38+»…) y se traducen por celdas. Antes BabelDOC juntaba todas las
  filas en un párrafo que se salía de la página.
- **Un solo tamaño de letra por párrafo y por tabla**: una celda con forma de párrafo ya no se parte
  en frases ajustadas por separado (trozos con letra diminuta y saltos de línea arbitrarios). Los
  títulos y las celdas que ocupan varias columnas ya no se pisan.
- **Palabras partidas a mitad** («se p-ueden», «P / ublishing»): el párrafo se recompone entero, con
  cortes por palabras y un único tamaño (puede crecer hacia el hueco libre de debajo). Si ni así cabe,
  se queda como estaba, con el guion.
- **Índices y listas**: cada entrada del índice va en su línea, con los puntos guía y el número de
  página; las listas de líneas cortas (bibliografías, créditos) ya no se funden en un párrafo.
- **Marcadores del PDF traducidos** (una petición por documento). En el bilingüe apuntan a su página.
- Títulos en mayúsculas («LANGUAGES OF NEHWON») y cabeceras («Page 8») que el modelo devolvía sin
  traducir ya no se dan por buenos. Se quitan los caracteres de control del original (el rombo tras
  «Corrupción:»). La capital decorativa ya no toma un «¡» o un «¿» como letra.

### Vista previa
- **Texto seleccionable y copiable** (capa de texto sobre cada página).
- **Buscador nuevo**: busca en el original o en la traducción (sin mezclar idiomas), palabras
  completas y sin distinguir tildes; resalta cada aparición como una selección, muestra la lista de
  resultados a la derecha con su sección del manual y pasa de uno a otro con ▲▼, Intro y Mayús+Intro
  sin perder la posición.
- **Zoom** como en los navegadores: Ctrl + / Ctrl − / Ctrl 0, Ctrl+rueda, porcentaje visible y botón
  para volver al 100 %. Al volver a entrar, zoom, modo de vista y búsqueda empiezan de cero.
- **Retraducir página** con su barra de progreso encima de la página. Corregido: la página nunca se
  sustituía en el PDF traducido (quedaba aparte un PDF suelto) y se perdía su marcador.
- La verificación dice «+15 % más largo que el original» en vez de «115 % de longitud traducida».

### Glosario
- **Términos del manual con traducción propuesta**: los nombres que la traducción dejó igual se
  proponen igual (sin gastar cuota) y el resto («Fate», «Strength») se piden al modelo en una sola
  petición. Antes todos se proponían sin traducir.
- Al vaciar el filtro, la lista se coloca en la última fila editada en vez de volver al principio.

### Modelo y cuota
- **Por defecto, Gemini 3.8 Flash** (el mejor modelo con plan gratuito según la página oficial de
  precios), con **3.6 Flash** de respaldo y **3.5 Flash-Lite** al final. Cada modelo tiene su propia
  cuota diaria. Los ajustes que tenían Flash-Lite o 3.5 Flash por defecto se actualizan solos.
- Corregido: al agotarse la cuota se pasaba a un «flash» en vez de al Flash-Lite. El modelo ligero
  solo puede ser un Flash-Lite, y el asistente pone el modelo anterior al final del respaldo.

### Registro y ayuda
- **Registro exhaustivo solo en las beta**, según el número de versión (en las estables, lo necesario).
- **«Exportar todo»** (Ayuda): un ZIP con el registro, los ajustes, la versión, el sistema, el consumo
  y el estado de los trabajos, sin claves, correos, nombre de usuario ni nombres de archivo.

## [0.3.0-beta.3] — 2026-12-10 (beta)
### Añadido
- **Términos del manual** (botón «🔎 Términos» en cada trabajo): busca en local, sin gastar cuota, los
  nombres propios que se repiten (lugares, dioses, facciones…) y los añade arriba en el glosario,
  resaltados y con cuántas veces aparecen, para fijar su traducción antes de traducir. Descarta
  palabras corrientes, abreviaturas de fichas, créditos, textos legales y la marca de agua de la
  tienda con el nombre del comprador.
- **Buscador en el visor**: busca a la vez en el original y en la traducción, dice cuántas veces
  aparece en cada página y salta a ella (Intro para buscar, Escape para cerrar).
- **Exportar a EPUB** (botón «📚 EPUB»): libro electrónico con el texto traducido para el móvil o un
  lector, con índice a partir de los títulos, sin cabeceras ni pies repetidos y con las palabras
  partidas unidas.
- **Retraducir una sola página** desde el visor («↻ Retraducir esta página»): se encola solo esa
  página, sin caché, y al terminar se sustituye en el PDF traducido y en el bilingüe.
- **Previsión de cuota**: al preparar un trabajo se dice si cabe en la cuota de hoy o cuántos días
  tardará, con el **límite diario aprendido** de cada modelo (el que indica Gemini al agotarse, o lo
  gastado ese día). En Ajustes, **gráfica de peticiones por día** y **desglose de errores** por causa
  (servicio saturado, límite por minuto, cuota, clave…).

### Mejorado
- **Mucho menos gasto cuando el modelo gratuito está saturado** (503 «high demand»): antes cada
  hilo reintentaba por su cuenta, cada fallo partía la petición conjunta en 8 y BabelDOC acababa
  pidiendo párrafo a párrafo. Ahora hay un freno común: todas las peticiones esperan juntas (5 s,
  10 s, 20 s… hasta 2 min), durante la racha solo sale una petición de prueba, y tras 10 minutos se
  pasa al modelo de respaldo o el trabajo se pausa 15 minutos y se reanuda solo.
- **Lotes más grandes**: 12 bloques por petición en vez de 8 (un tercio menos de peticiones). Los
  ajustes que tenían el valor por defecto anterior se actualizan solos.
- **Sin peticiones repetidas para lo que no se traduce**: los nombres, créditos, títulos de obras y
  líneas de índice que el modelo deja iguales ya no se vuelven a pedir uno a uno (BabelDOC lo tomaba
  como un fallo y repetía cada uno por separado).
- **Tablas**: cada celda se divide en sus elementos (listas de dioses, armas…), la última fila llega
  hasta el marco de la tabla y cada columna usa un único tamaño de letra.

### Cambiado
- **Estructura del proyecto en inglés y con menos archivos** (120 → 97): `pylore/engine/`
  (`pipeline`, `llm`, `layout`, `dropcaps`, `tables`), `pylore/providers/`, `system.py`, `i18n.py`,
  `pdftools.py`, `jobs.py`, `usage.py`, `glossary.py`, `web/server.py`, `web/static/`, `resources/`,
  `packaging/`, `docs/releases/` y pruebas agrupadas por tema.
- **Un solo lanzador por sistema**: `pylore.sh` / `pylore.bat` abren PyLore; `build` compila y
  `clean` limpia el equipo (sustituyen a Iniciar_, Compilar_ y Limpiar_PyLore).
- **Datos con nombres en inglés** (`data/`, `jobs/`, `settings.json`, `queue.json`, `history.json`,
  `usage.json`, `window/`, `glossary.csv`). Las carpetas y archivos de versiones anteriores se
  renombran solos al arrancar y la cola y el historial se corrigen: los trabajos a medias siguen
  donde estaban. Un `glosario.csv` junto a los PDF se sigue usando.

## [0.3.0-beta.2] — 2026-12-09 (beta)
### Corregido
- **AppImage: el navegador no se abría.** PyLore lanzaba el navegador (y el visor de PDF o el
  explorador) con las bibliotecas internas de la AppImage, y flatpak fallaba con «symbol lookup
  error». Ahora los programas del sistema se abren con el entorno limpio (`pylore/sistema.py`).
- **AppImage: la ventana propia no se abría** (código -6, falta `xcb-cursor0`). La biblioteca
  `libxcb-cursor` se obtiene antes de compilar y la compilación se detiene si no queda dentro.

## [0.3.0-beta.1] — 2026-12-09 (beta)
### Añadido
- **Contador de consumo real**: peticiones (correctas y con error) y tokens de entrada, razonamiento
  y salida, por día y modelo (`datos/consumo.json`), en Ajustes → «Consumo de hoy» y en directo en
  cada trabajo.
- **Cuota agotada**: el trabajo muestra lo gastado hoy por modelo, la cuenta atrás hasta que se
  renueva y una casilla «Retomar automáticamente» (si se desmarca, espera a «Reanudar ahora»).
- **Confirmar antes de traducir**: lo que se añade queda «Pendiente de confirmar» con un resumen
  (idioma, páginas, peticiones estimadas, modelo) y los botones «▶ Traducir» / «▶ Traducir todo»; la
  tarjeta nueva se resalta.
- **Visor con desplazamiento continuo**: todas las páginas en filas (original | traducción) con la
  rueda del ratón; los rótulos quedan fijos arriba.
- Asistente de clave: botón «📋 Pegar», comprobación automática al pegar y aviso de qué proveedores
  tienen plan gratuito (hoy, solo Gemini).

- **Capitales decorativas**: la letra inicial grande se conserva. Antes se traducía sola («T» → «L»),
  dejaba media palabra en el original («his»), encogía el texto de al lado y pisaba el título. Ahora
  PyLore traduce ese párrafo entero (una petición por tramo), dibuja la nueva inicial en su sitio y
  compone el texto a su alrededor con la letra y el tamaño del resto de la página. Todas las capitales
  usan el mismo estilo, una capital enmarcada genérica, para que el documento sea uniforme.
- **Tablas con filetes horizontales** («Tirada | Resultado»): BabelDOC las fundía en un párrafo
  mezclado. Ahora PyLore las detecta por sus filetes, las traduce celda a celda (una petición por
  tramo) y escribe cada celda en su sitio, reduciendo la letra si no cabe. En el DCC 101 hay cinco
  (págs. 6, 7, 9, 12 y 18).
- **Palabras partidas sin guion**: cuando la traducción no cabe ni con la letra al mínimo, BabelDOC
  parte palabras por cualquier letra («de s / u propia», «aq / uí»). PyLore localiza esos cortes
  (la línea no acaba en espacio y la palabra unida existe en el documento) y añade el guion que
  falta. En el DCC 101 eran 28.
- **Traducción que ya existe**: al pulsar «▶ Traducir» (o «Traducir todo») se pregunta si se
  sobrescribe. Si se acepta, se borra la anterior y se traduce desde cero, sin usar la caché. Sustituye
  a la casilla «Volver a traducir aunque ya esté traducido».
- **Script de limpieza** (`Limpiar_PyLore.sh` / `.bat`): borra, preguntando grupo a grupo, lo que
  PyLore deja en el equipo (datos, caché del motor, entorno, accesos directos, versiones antiguas).
  Nunca toca los PDF ni sus traducciones.

### Cambiado
- El progreso dice «Traduciendo párrafos: 3 de 154» en lugar de «Traduciendo (3/154)».
- El visor ya no muestra el rótulo «Página X» en la esquina de cada página.
- Al agotarse la cuota de un modelo de Gemini y pasar a otro, el aviso aclara que el siguiente tiene
  su propio límite diario (la cuota gratuita va por modelo).
- La traducción usa una letra con o sin remates según el original (Noto Serif / Noto Sans), en vez
  de siempre la misma.
- Reglas de traducción más explícitas (fichas de estadísticas, títulos en mayúsculas, cabeceras,
  palabras partidas con guion); con el modelo ligero, las fichas pasan a respetar las abreviaturas.
- «Llevas…» y la duración cuentan solo el tiempo traduciendo, no las esperas de cuota.
- **Modelo ligero por defecto** (`gemini-3.5-flash-lite`, 500 peticiones gratis al día) y, si el
  principal agota su cuota, la traducción sigue sola con el modelo ligero del mismo proveedor.
- **Windows portátil**: un `.zip` (`PyLore-x.y.z-Windows-x64.zip`) en lugar del instalador; los
  datos siguen en la carpeta del usuario.

## [2.2.2] — 2026-12-09
Primera publicación con los cambios de 2.2.1, que no llegó a publicarse.

### Corregido
- La compilación automática de Linux fallaba: la prueba de la ventana no se saltaba en los servidores
  de GitHub sin bibliotecas gráficas (`libEGL`). Además, las pruebas que fallen en GitHub Actions
  aparecen ahora como anotaciones.

## [2.2.1] — 2026-12-08 (no publicada)
### Corregido
- **La ventana de PyLore se cerraba al primer clic** (AppImage, instalador de Windows y lanzadores):
  pywebview 6.2.1 respondía a la petición de permiso de notificaciones con un tipo que PyQt6 6.12
  rechaza, y PyQt6 cierra el programa ante cualquier error así. Se corrige esa respuesta, la ventana
  ya no pide ese permiso y cualquier error inesperado de la ventana se registra sin cerrar PyLore.
- La estimación de peticiones tiene en cuenta la agrupación de lotes (antes exageraba unas 4 veces:
  26 páginas, 244 → 63).

### Añadido
- **👁 Vista previa** disponible desde que empieza la traducción (antes, solo al terminar el primer
  tramo): muestra el original y cada tramo traducido en cuanto está listo.
- `Compilar_PyLore.sh` / `Compilar_PyLore.bat` (`empaquetado/compilar.py`): compilan desde cero,
  borran los restos de compilaciones anteriores, pasan las pruebas y dejan en `dist/` solo la
  AppImage o el instalador. GitHub Actions usa el mismo script.
- Variable `PYLORE_PUERTO` para abrir una segunda instancia en otro puerto (pruebas).

## [2.2.0] — 2026-12-08
### Añadido
- **Traducción a cualquier idioma**: selector «Traducir a» con 19 idiomas de destino (variantes
  regionales de español, portugués y chino incluidas) y detección automática del idioma de origen,
  también por escritura (japonés, chino, coreano, ruso, ucraniano, griego). Opción `--destino` en la
  línea de comandos.
- Glosario por idioma de destino (tercera columna opcional `idioma`; sin ella, español).
- README en inglés (`README.md`) y en español (`README.es.md`) con selector de idioma.
- **Interfaz en inglés**: selector ES/EN en la cabecera (por defecto, el idioma del sistema). Un
  único catálogo (`pylore/recursos/i18n/en.json`) traduce la interfaz y los mensajes del servidor;
  `empaquetado/extraer_textos.py` y una prueba avisan si falta algún texto por traducir.
- Si una petición conjunta falla por un error pasajero (servicio saturado, respuesta cortada), se
  reenvía cada lote por separado en lugar de que BabelDOC lo retraduzca párrafo a párrafo.

### Corregido
- El botón de tema alterna siempre entre claro y oscuro (antes, uno de cada tres clics no cambiaba nada).

### Cambiado
- **Menos peticiones y tokens**: los lotes de párrafos que BabelDOC prepara a la vez se envían en
  una sola petición (ajuste «Lotes de texto por petición», 8 por defecto). Medido en 10 páginas de
  un manual: 71 → 18 peticiones (−75 %) y −59 % de tokens de entrada.
- Razonamiento **bajo** por defecto: con «medio», el razonamiento era el 51 % de los tokens.
  En 2 páginas con gemini-4-hydrogen: 7 → 1 petición y 15.641 → 3.495 tokens (−78 %).
- Instrucciones de traducción en inglés y más compactas: 358 → 238 tokens por petición (−34 %).
- Los PDF traducidos llevan el código del idioma en el nombre (`-es`, `-pt-br`, `-ja`…).
- Compilación automática: acciones de GitHub actualizadas a versiones con Node 24 (Node 20 está
  obsoleto en GitHub Actions).
- Cada versión publicada lleva notas en inglés y castellano (`docs/versiones/vX.Y.Z.md`); el flujo
  de publicación no compila si faltan.

## [2.1.1] — 2026-12-05
### Corregido
- La receta de PyInstaller (`empaquetado/PyLore.spec`) no estaba en el repositorio y la compilación
  automática del instalador y la AppImage fallaba.

## [2.1.0] — 2026-12-05
### Añadido
- Nuevo nombre: **PyLore**. Aplicación de escritorio con ventana propia (Qt WebEngine), instalador
  de Windows y AppImage de Linux.
- Proveedores **OpenAI (ChatGPT)** y **Anthropic (Claude)** además de Gemini, con asistente de clave,
  claves en el llavero del sistema y lista de modelos en vivo.
- **Resistencia a cuotas**: modelos de respaldo, espera automática hasta que se renueva la cuota y
  traducción por tramos que se reanuda donde se quedó.
- **Vista previa comparativa** (original y traducción lado a lado) durante la traducción.
- Editor de glosario, pausar y reordenar la cola, reintentar, estimación de peticiones, avisos al
  terminar, tema claro y oscuro.
- Integración continua y compilación automática de versiones con GitHub Actions.

## [2.0.0] — 2026-12-05
### Cambiado
- Motor migrado de pdf2zh 1.9.11 a **BabelDOC 0.7.1**: ahora se traducen las cursivas y las tablas.
- Traductor propio con `google-genai` y `thinking_level`, reintentos y cancelación inmediata.
- Interfaz web local en lugar del selector de archivos de consola.
- Verificación de completitud que detecta texto sin traducir.
