# Cómo contribuir a PyLore

¡Gracias por tu interés! Las contribuciones son bienvenidas: errores, mejoras de traducción, de la
interfaz, nuevos proveedores…

## Antes de empezar
- Abre una [incidencia](https://github.com/jorgegutisego95/PyLore/issues) para comentar cambios grandes.
- Todo el texto visible para el usuario se escribe en **castellano de España**, claro y sin jerga técnica,
  y se traduce al inglés en `pylore/recursos/i18n/en.json`:
  - en la interfaz, los textos fijos se traducen solos; los que llevan datos van con `t("… {n} …", { n })`;
  - en Python, `tr("… {n} …", n=…)` al mostrar, o `N_("…")` si el texto se guarda antes de mostrarse;
  - `python empaquetado/extraer_textos.py` lista lo que falta (la prueba `tests/test_textos.py` falla si falta algo).
- Nunca subas claves de API, archivos `.env` ni PDF de terceros con derechos de autor.

## Entorno de desarrollo
```bash
uv venv --python 3.12 .venv-linux
uv pip install --python .venv-linux/bin/python -r requirements-dev.txt
.venv-linux/bin/python -m pytest
```
En Windows, usa `.venv` y `.venv\Scripts\python.exe`.

## Normas
- Código con tipos, `pathlib` y nombres en español, como el resto del proyecto.
- Cada cambio de comportamiento lleva su prueba en `tests/`. Las pruebas no pueden gastar cuota
  ni tocar el llavero real (usa los *fixtures* de `tests/conftest.py`).
- Si cambias el motor o la versión de BabelDOC, pasa también la prueba real:
  `TRADUCTOR_PRUEBA_REAL=1 pytest tests/test_regresion_real.py`.
- Mensajes de commit en castellano y en imperativo («Añade…», «Corrige…»).

## Pull requests
1. Crea una rama desde `main`.
2. Asegúrate de que `pytest` pasa.
3. Describe qué cambia y por qué; añade capturas si toca la interfaz.

## Publicar una versión
Cada versión lleva notas en **inglés y castellano** en `docs/versiones/vX.Y.Z.md` (formato en
[docs/versiones/README.md](docs/versiones/README.md)). Sin ellas, el flujo «Publicar versión» no compila.

Al contribuir aceptas que tu aportación se distribuya bajo la licencia AGPL-3.0 del proyecto.
