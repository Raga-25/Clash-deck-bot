"""Anti-doublon des lancements programmés.

GitHub lance parfois ses horaires très en retard, alors que le cron job ou le chef d'orchestre a déjà fait le travail.
Appelé au début d'un lancement programmé (schedule), ce script regarde dans l'historique des lancements GitHub si
le même horaire a déjà été couvert par un autre lancement réussi ou en cours :
  - un lancement manuel ou de rattrapage (workflow_dispatch) fait pour la même tâche, depuis l'heure prévue ;
  - ou un autre lancement programmé du même horaire, parti avant celui-ci.
Si oui, il écrit skip=1 : le workflow s'arrête sans rien publier. Les lancements à la main ne passent jamais par ici,
ils publient toujours. Les horaires GitHub restent en place : si le cron job ne tourne pas, c'est GitHub qui publie.

Usage : python3 deja_lance.py <fichier.yml>
Variables : GITHUB_EVENT_NAME, SCHEDULE (github.event.schedule), GITHUB_REPOSITORY, GITHUB_RUN_ID, GH_TOKEN, GITHUB_OUTPUT.
Ce fichier est identique dans les 3 dépôts.
"""
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

API = "https://api.github.com"
MARGE_MIN = 2          # un lancement parti jusqu'à 2 min avant l'heure prévue compte (cron job un peu en avance)
REMONTER_H = 24 * 8    # on cherche l'heure prévue jusqu'à 8 jours en arrière


# ---------- tâche attendue pour un horaire (même chose que dans le titre « dispatch <tâche> » des lancements manuels) ----------
def _deckbot(c):
    return {"20 */6 * * *": "collect", "50 5 * * 1": "synergies", "40 4,16 * * *": "historique"}.get(c, "repondre")


TACHE = {
    "analyse.yml": lambda c: "normal",
    "analyse3.yml": lambda c: "normal",
    "cartes.yml": lambda c: "report" if c == "30 9 * * 1" else "collect",
    "faits.yml": lambda c: {"0 20 * * 0": "weekly", "30 12 * * 1": "war"}.get(c, "daily"),
    "faits3.yml": lambda c: {"10 20 * * 0": "weekly", "40 12 * * 1": "war"}.get(c, "daily"),
    "gdc.yml": lambda c: "report" if c == "40 12 * * 1" else "collect",
    "joueur.yml": lambda c: "snap" if c == "5 20 * * 0" else "publier",
    "gazette.yml": lambda c: "hebdo" if c == "23 12,13,14 * * 0" else "flash",
    "deckbot.yml": _deckbot,
    "gta6-encyclopedia.yml": lambda c: "collecte" if c == "17 7 * * *" else "publication_seule",
    "bilan_beta.yml": lambda c: ("auto", "live", "final"),
    "film_guerre.yml": lambda c: "publier",
    "equipe_type.yml": lambda c: "publier",
    "portrait.yml": lambda c: "publier",
    "mots_fleches.yml": lambda c: "publier",
    "loupe.yml": lambda c: "publier",
    "deck_builder.yml": lambda c: "catalogue",
    "coach.yml": lambda c: "epingle",
}


def tache(fichier, expr):
    """Tâche(s) attendue(s) pour cet horaire, sous forme de tuple."""
    t = TACHE.get(fichier, lambda c: "normal")(expr)
    return t if isinstance(t, tuple) else (t,)


def debut_fenetre(fichier, prevu):
    """Les bilans couvrent toute la journée de guerre terminée : un lancement fait depuis la fin de journée
    (9h40 UTC ; 10h30 le lundi, jour du bilan final) compte, même avant l'heure prévue."""
    if fichier in ("bilan.yml", "bilan3.yml", "bilan_beta.yml"):
        h, m = (10, 30) if prevu.weekday() == 0 else (9, 40)
        return min(prevu, prevu.replace(hour=h, minute=m))
    return prevu - dt.timedelta(minutes=MARGE_MIN)


# ---------- cron ----------
def _champ(texte, bas, haut):
    res = set()
    for part in texte.split(","):
        pas = 1
        if "/" in part:
            part, p = part.split("/")
            pas = int(p)
        if part == "*":
            a, b = bas, haut
        elif "-" in part:
            a, b = (int(x) for x in part.split("-"))
        else:
            a = int(part)
            b = haut if pas != 1 else a
        res.update(range(a, b + 1, pas))
    return res


def lire_cron(expr):
    m, h, jm, mois, js = expr.split()
    return {"min": _champ(m, 0, 59), "heure": _champ(h, 0, 23), "jm": _champ(jm, 1, 31), "mois": _champ(mois, 1, 12),
            "js": {0 if x == 7 else x for x in _champ(js, 0, 7)}, "jm_libre": jm == "*", "js_libre": js == "*"}


def correspond(c, t):
    if t.minute not in c["min"] or t.hour not in c["heure"] or t.month not in c["mois"]:
        return False
    ok_jm, ok_js = t.day in c["jm"], (t.weekday() + 1) % 7 in c["js"]
    if c["jm_libre"] or c["js_libre"]:
        return ok_jm and ok_js
    return ok_jm or ok_js


def heure_prevue(expr, maintenant):
    """Dernière heure prévue par ce cron, au plus tard maintenant."""
    c = lire_cron(expr)
    t = maintenant.replace(second=0, microsecond=0)
    for _ in range(REMONTER_H * 60):
        if correspond(c, t):
            return t
        t -= dt.timedelta(minutes=1)
    return None


# ---------- décision ----------
def titre_compte(titre, expr, attendu):
    """Le lancement fait-il la même tâche ? Titres posés par run-name : « cron <horaire> » ou « dispatch <tâche> ».
    Un titre d'un autre format (lancement d'avant cette mise à jour) compte, par prudence contre les doublons."""
    if titre.startswith("cron "):
        return titre == f"cron {expr}"
    if titre.startswith("dispatch "):
        return titre[len("dispatch "):] in attendu
    return True


def couvert_par(lancements, moi, expr, fichier, debut):
    """Le lancement qui a déjà couvert cet horaire, ou None."""
    attendu = tache(fichier, expr)
    for r in sorted(lancements, key=lambda x: x["id"]):
        if r["id"] == moi:
            continue
        cree = dt.datetime.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        if cree < debut:
            continue
        if not (r.get("conclusion") == "success" or r.get("status") != "completed"):
            continue                                     # échoué ou annulé : ne compte pas, on refait
        if r.get("event") == "schedule" and r["id"] > moi:
            continue                                     # deux lancements programmés : le premier parti publie
        if r.get("event") not in ("schedule", "workflow_dispatch"):
            continue
        if not titre_compte(r.get("display_title") or r.get("name") or "", expr, attendu):
            continue
        return r
    return None


def lire_lancements(depot, fichier, depuis, jeton):
    q = urllib.parse.urlencode({"created": ">=" + depuis.strftime("%Y-%m-%dT%H:%M:%SZ"), "per_page": 100})
    req = urllib.request.Request(f"{API}/repos/{depot}/actions/workflows/{fichier}/runs?{q}",
                                 headers={"Authorization": f"Bearer {jeton}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("workflow_runs", [])


def ecrire(skip):
    sortie = os.environ.get("GITHUB_OUTPUT")
    if sortie:
        with open(sortie, "a", encoding="utf-8") as f:
            f.write(f"skip={1 if skip else 0}\n")


def main():
    fichier = sys.argv[1]
    expr = os.environ.get("SCHEDULE", "").strip()
    if os.environ.get("GITHUB_EVENT_NAME") != "schedule" or not expr:
        ecrire(False)
        return 0
    maintenant = dt.datetime.now(dt.timezone.utc)
    prevu = heure_prevue(expr, maintenant)
    if prevu is None:
        ecrire(False)
        return 0
    debut = debut_fenetre(fichier, prevu)
    try:
        lancements = lire_lancements(os.environ["GITHUB_REPOSITORY"], fichier, debut, os.environ["GH_TOKEN"])
    except Exception as e:  # noqa: BLE001 - en cas de doute, on publie plutôt que de rater
        print(f"Historique des lancements illisible ({e}) : on continue normalement.")
        ecrire(False)
        return 0
    r = couvert_par(lancements, int(os.environ.get("GITHUB_RUN_ID", "0")), expr, fichier, debut)
    if r:
        source = "lancement manuel / cron job / rattrapage" if r.get("event") == "workflow_dispatch" else "autre lancement programmé"
        print(f"Horaire de {prevu:%d/%m %H:%M} UTC déjà fait par le lancement n° {r.get('run_number')} ({source}, "
              f"{r.get('created_at')}) : celui-ci s'arrête pour éviter un doublon.")
        ecrire(True)
    else:
        print(f"Horaire de {prevu:%d/%m %H:%M} UTC pas encore fait : on continue.")
        ecrire(False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
