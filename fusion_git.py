"""Termine un « git pull --rebase » bloqué par un conflit sur les historiques du coach (historique/*.json).

Deux tâches (le coach et la mise à jour de l'historique) peuvent enregistrer le même joueur en même temps.
Au lieu d'abandonner, on fusionne les deux versions : on garde TOUS les combats de chacune (sans doublon),
les cartes des deux, et le nom / la date de mise à jour de la version la plus récente.
Si un conflit touche un autre fichier, on ne devine rien : code de sortie 1 (le workflow abandonne et réessaie).
"""
import json
import os
import subprocess
import sys

MAX_COMBATS = 300


def git(*args, check=True):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)} : {r.stderr.strip()}")
    return r


def version(etape, chemin):
    """Contenu JSON d'une version du fichier en conflit (2 = branche distante, 3 = notre enregistrement), ou None."""
    r = git("show", f":{etape}:{chemin}", check=False)
    if r.returncode:
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def fusionner(a, b):
    """Fusionne deux historiques d'un même joueur sans rien perdre."""
    if a is None or b is None:
        return a if b is None else b
    recent, ancien = (a, b) if str(a.get("maj", "")) >= str(b.get("maj", "")) else (b, a)
    out = dict(ancien)
    out.update(recent)
    cartes = dict(ancien.get("cartes") or {})
    cartes.update(recent.get("cartes") or {})
    out["cartes"] = cartes
    combats = {}
    for r in (ancien.get("combats") or []) + (recent.get("combats") or []):
        if r:
            combats[r[0]] = r
    out["combats"] = [combats[k] for k in sorted(combats)][-MAX_COMBATS:]
    return out


def en_rebase():
    gitdir = git("rev-parse", "--git-dir").stdout.strip()
    return os.path.isdir(os.path.join(gitdir, "rebase-merge")) or os.path.isdir(os.path.join(gitdir, "rebase-apply"))


def resoudre():
    conflits = [c for c in git("diff", "--name-only", "--diff-filter=U").stdout.split("\n") if c]
    if not conflits:
        return True
    autres = [c for c in conflits if not (c.startswith("historique/") and c.endswith(".json"))]
    if autres:
        print("Conflit sur d'autres fichiers que l'historique, pas de fusion automatique : " + ", ".join(autres))
        return False
    for chemin in conflits:
        fusion = fusionner(version(2, chemin), version(3, chemin))
        if fusion is None:
            print(f"Aucune version lisible de {chemin} : pas de fusion automatique.")
            return False
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as f:
            json.dump(fusion, f, ensure_ascii=False, separators=(",", ":"))
        git("add", chemin)
        print(f"Fusionné : {chemin} ({len(fusion.get('combats') or [])} combats)")
    return True


def main():
    for _ in range(20):
        if not en_rebase():
            return 0
        if not resoudre():
            return 1
        r = subprocess.run(["git", "-c", "core.editor=true", "rebase", "--continue"], capture_output=True, text=True)
        if r.returncode and not en_rebase():
            print(r.stdout + r.stderr)
            return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
