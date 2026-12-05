# Registro de cambios

## [Sin publicar]
### Cambiado
- Compilación automática: acciones de GitHub actualizadas a versiones con Node 24 (Node 20 está
  obsoleto en GitHub Actions).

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
