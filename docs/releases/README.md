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
- Windows: `PyLore-X.Y.Z-Windows-x64-Setup.exe` (instalador) o `PyLore-X.Y.Z-Portable-Windows-x64.zip` (portable) · Linux: `PyLore-X.Y.Z-x86_64.AppImage`

---

## Español

**PyLore X.Y.Z**: resumen en una línea.

### Novedades
- …

### Corregido
- …

### Descargas
- Windows: `PyLore-X.Y.Z-Windows-x64-Setup.exe` (instalador) o `PyLore-X.Y.Z-Portable-Windows-x64.zip` (portable) · Linux: `PyLore-X.Y.Z-x86_64.AppImage`
```

Antes de publicar conviene compilar y probar en local con `./pylore.sh build` (Linux) o
`pylore.bat build` (Windows), que usan el mismo script que GitHub Actions.

Pasos para publicar: actualizar `CHANGELOG.md`, la versión en `pylore/__init__.py`, escribir `docs/releases/vX.Y.Z.md`, hacer commit y crear la etiqueta
`vX.Y.Z`.

Windows y Linux se publican en cuanto compilan, sin esperar al Mac: GitHub a veces no tiene Mac libres
y cancela ese trabajo («The job was not acquired by Runner»). Cuando el Mac compila, el trabajo
`publicar-macos` añade su zip a la misma versión y rehace `SHA256SUMS.txt`. Si se cancela, abre la
ejecución en *Actions* y pulsa **Re-run failed jobs** (no recompila Windows ni Linux). Si sigue sin haber
Mac, usa *Actions → Compilar Mac → Run workflow* con la etiqueta (`v0.6.2`) y, si hace falta, otra
máquina (`macos-14`, `macos-latest`): compila esa versión y añade su zip y su suma con el mismo script
(`packaging/subir_mac.sh`). Mientras falte el
zip, PyLore en Mac avisa de la versión nueva con el enlace a su página, sin intentar instalarla.
