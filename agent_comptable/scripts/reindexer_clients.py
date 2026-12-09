"""Reconstruit index.json de chaque dossier client depuis le disque et vérifie les empreintes.

  sudo -u _huisweb /Library/HuisAdmin/venv/bin/python3 /Library/HuisAdmin/app/agent_comptable/scripts/reindexer_clients.py --clients /Library/HuisAdmin/clients [--id <id client>]
Code de sortie 1 si un fichier a disparu ou a changé de contenu (signalé, jamais « réparé »).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from huisadmin import dossiers  # noqa: E402


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--clients", required=True)
    a.add_argument("--id")
    o = a.parse_args(argv)
    d = dossiers.Dossiers(o.clients)
    probleme = False
    for id_ in [o.id] if o.id else d.clients():
        r = d.reindexer(id_)
        if r is None:
            print(f"{id_} : pas de dossier")
            continue
        n = len(d.index(id_)["fichiers"])
        print(f"{id_} : {n} fichier(s) ; nouveaux {len(r['nouveaux'])}, disparus {len(r['disparus'])}, "
              f"modifiés {len(r['modifies'])}")
        for k in ("disparus", "modifies"):
            for p in r[k]:
                print(f"  {k.upper()} : {p}")
        probleme |= bool(r["disparus"] or r["modifies"])
    return 1 if probleme else 0


if __name__ == "__main__":
    sys.exit(main())
