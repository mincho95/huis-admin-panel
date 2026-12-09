"""Écrit docs/dossier.schema.json : enveloppe dossier_final + copie du schéma de fiche du panel.

Lancer depuis AdminPanel :  python3 -I agent_comptable/scripts/exporter_schema.py
"""
import json
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RACINE)
from huisadmin import fiche  # noqa: E402

schema = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "dossier_final.json (Huis, agent comptable)",
    "description": "Dossier client figé au moment de l'envoi à l'agent comptable. sha256 = empreinte de la forme "
                   "canonique de « dossier » (JSON, clés triées, séparateurs ',' et ':', UTF-8).",
    "type": "object", "additionalProperties": False,
    "required": ["schema_version", "fige_le", "sha256", "dossier"],
    "properties": {
        "schema_version": {"enum": ["dossier_final/1"]},
        "fige_le": {"type": "string", "maxLength": 40},
        "sha256": {"type": "string", "minLength": 64, "maxLength": 64},
        "dossier": {"title": f"Fiche client v{fiche.VERSION}", **fiche.SCHEMA_FICHE},
    },
}
with open(os.path.join(RACINE, "agent_comptable", "docs", "dossier.schema.json"), "w", encoding="utf-8") as f:
    json.dump(schema, f, ensure_ascii=False, indent=1)
    f.write("\n")
print("docs/dossier.schema.json écrit (fiche v%s)" % fiche.VERSION)
