#!/bin/sh
# Añade el zip de Mac a una versión ya publicada en GitHub: primero su suma en SHA256SUMS.txt y luego el
# zip, para que ningún Mac vea el zip sin su suma. Lo usan «Publicar versión» y «Compilar Mac».
# Uso: subir_mac.sh <etiqueta> <carpeta con PyLore-*-macOS-arm64.zip>
# Necesita `gh` con GH_TOKEN y GH_REPO.
set -eu
etiqueta=$1
carpeta=$2
zip=$(ls "$carpeta"/PyLore-*-macOS-arm64.zip)
nombre=$(basename "$zip")
trabajo=$(mktemp -d)
gh release download "$etiqueta" --pattern SHA256SUMS.txt --dir "$trabajo"
test -s "$trabajo/SHA256SUMS.txt"  # sin las sumas de Windows y Linux no se sigue
grep -v "  $nombre\$" "$trabajo/SHA256SUMS.txt" > "$trabajo/nuevo.txt" || true
(cd "$carpeta" && sha256sum "$nombre") >> "$trabajo/nuevo.txt"
mv "$trabajo/nuevo.txt" "$trabajo/SHA256SUMS.txt"
cat "$trabajo/SHA256SUMS.txt"
gh release upload "$etiqueta" "$trabajo/SHA256SUMS.txt" --clobber
gh release upload "$etiqueta" "$zip" --clobber
