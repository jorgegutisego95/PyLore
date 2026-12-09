#!/usr/bin/env bash
# PyLore — borra lo que PyLore deja en el equipo (datos, cachés, entorno, accesos directos y
# versiones antiguas), preguntando grupo a grupo. Nunca toca tus PDF ni sus traducciones.
# Opciones: --simular (solo enseña qué borraría), --si (todo salvo las claves, sin preguntar).
cd "$(dirname "$(readlink -f "$0")")" || exit 1
python3 empaquetado/limpiar.py "$@"
status=$?
if [ -z "${1:-}" ] && [ ! -t 0 ]; then sleep 5; fi
exit $status
