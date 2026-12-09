"""Añade traducciones al catálogo inglés: python empaquetado/anadir_traducciones.py nuevas.json

nuevas.json = {"texto en español": "English text", …}. Mantiene el orden alfabético del catálogo.
"""

import json
import sys
from pathlib import Path

CATALOGO = Path(__file__).resolve().parents[1] / "pylore" / "recursos" / "i18n" / "en.json"
actual = json.loads(CATALOGO.read_text(encoding="utf-8"))
nuevas = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
comentario = {k: v for k, v in actual.items() if k.startswith("_")}
resto = {k: v for k, v in actual.items() if not k.startswith("_")} | nuevas
CATALOGO.write_text(json.dumps(comentario | dict(sorted(resto.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(f"{len(nuevas)} traducciones añadidas; el catálogo tiene {len(resto)}.")
