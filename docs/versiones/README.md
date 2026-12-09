# Notas de versión

Cada versión publicada tiene aquí su archivo `vX.Y.Z.md` (por ejemplo `v2.2.0.md`). Las betas llevan
sufijo (`v0.3.0-beta.1.md`, etiqueta `v0.3.0-beta.1`) y GitHub las marca como versión preliminar. El flujo
**Publicar versión** lo usa como texto de la versión en GitHub y **no compila si falta**, si le falta
alguno de los dos apartados o si `pylore/__init__.py` no coincide con la etiqueta.

Formato (los dos apartados son obligatorios y van en este orden):

```markdown
## English

**PyLore X.Y.Z** — one-line summary.

### New
- …

### Fixed
- …

### Downloads
- Windows: `PyLore-X.Y.Z-Windows-x64.zip` · Linux: `PyLore-X.Y.Z-x86_64.AppImage`

---

## Español

**PyLore X.Y.Z**: resumen en una línea.

### Novedades
- …

### Corregido
- …

### Descargas
- Windows: `PyLore-X.Y.Z-Windows-x64.zip` · Linux: `PyLore-X.Y.Z-x86_64.AppImage`
```

Antes de publicar conviene compilar y probar en local con `./Compilar_PyLore.sh` (Linux) o
`Compilar_PyLore.bat` (Windows), que usan el mismo script que GitHub Actions.

Pasos para publicar: actualizar `CHANGELOG.md`, la versión en `pylore/__init__.py`, escribir `docs/versiones/vX.Y.Z.md`, hacer commit y crear la etiqueta
`vX.Y.Z`.
