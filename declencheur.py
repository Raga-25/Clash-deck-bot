"""Chef d'orchestre : rattrape les lancements programmés que GitHub n'a pas faits.

À appeler régulièrement (toutes les 10 minutes) par un service de cron externe, qui lance le workflow « declencheur.yml ».
Pour chaque workflow des dépôts surveillés, le script lit les horaires `cron:` du fichier .yml, cherche la dernière heure prévue,
et si aucun lancement n'a eu lieu depuis (et que l'heure est passée de plus de 25 minutes), il déclenche le workflow à la main
avec les mêmes réglages que l'horaire manqué. Un workflow qui a tourné à l'heure n'est jamais relancé.

Variables d'environnement :
  GH_TOKEN             jeton GitHub (fine-grained) avec « Actions : lecture et écriture » et « Contents : lecture » sur les dépôts
  DECLENCHEUR_DEPOTS   dépôts surveillés, séparés par des virgules (défaut : les 3 dépôts de Raga-25)
  DISCORD_WEBHOOK_LOGS (facultatif) webhook pour être prévenu quand le script lui-même échoue
Options : --dry (n'envoie rien, affiche ce qui serait déclenché)
"""
import base64
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

import deja_lance

API = "https://api.github.com"
DEPOTS_DEFAUT = "Raga-25/Clash-bilan,Raga-25/Clash-deck-bot,Raga-25/GTA6-Encyclopedia"

DELAI_MIN = 25                  # minutes : on ne rattrape qu'un horaire passé de plus de 25 min (GitHub est parfois en retard)
RETARD_MAX_H = 4                # heures : au-delà, un horaire manqué est considéré comme perdu (sauf réglage ci-dessous)
RETARD_MAX_PAR_FICHIER = {"warroom.yml": 2, "hall_of_fame.yml": 2}
FREQUENT_MIN = 15               # un horaire qui revient au moins tous les 15 min est « fréquent » : on vérifie juste qu'un lancement a eu lieu récemment
FENETRE_FREQUENT_MIN = 14


def mode_deckbot(cron):
    return {"20 */6 * * *": "collect", "50 5 * * 1": "synergies", "40 4,16 * * *": "historique"}.get(cron, "repondre")


# Réglages à donner au workflow selon l'horaire manqué (ce que le workflow déduit lui-même de l'horaire quand GitHub le lance).
ENTREES = {
    "analyse.yml": lambda c: {"mode": "normal"},
    "analyse3.yml": lambda c: {"mode": "normal"},
    "cartes.yml": lambda c: {"mode": "report" if c == "30 9 * * 1" else "collect"},
    "faits.yml": lambda c: {"mode": {"0 20 * * 0": "weekly", "30 12 * * 1": "war"}.get(c, "daily")},
    "faits3.yml": lambda c: {"mode": {"10 20 * * 0": "weekly", "40 12 * * 1": "war"}.get(c, "daily")},
    "gdc.yml": lambda c: {"mode": "report" if c == "40 12 * * 1" else "collect"},
    "joueur.yml": lambda c: {"mode": "snap" if c == "5 20 * * 0" else "publier"},
    "gazette.yml": lambda c: {"edition": "hebdo" if c == "23 12,13,14 * * 0" else "flash"},
    "deckbot.yml": lambda c: {"mode": mode_deckbot(c)},
    "gta6-encyclopedia.yml": lambda c: {"operation": "collecte" if c == "17 7 * * *" else "publication_seule"},
}
FICHIERS_IGNORES = {"tests.yml", "install-project.yml", "sonde_hof.yml", "verif_cartes.yml", "declencheur.yml", "installer-zip.yml", "restaurer-sauvegarde.yml"}


# ---------- cron ----------
def _champ(texte, bas, haut):
    """Valeurs permises d'un champ cron (*, */n, a, a-b, a-b/n, listes)."""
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
    champs = expr.split()
    if len(champs) != 5:
        raise ValueError(f"cron invalide : {expr!r}")
    m, h, jm, mois, js = champs
    dow = {0 if x == 7 else x for x in _champ(js, 0, 7)}
    return {"min": _champ(m, 0, 59), "heure": _champ(h, 0, 23), "jm": _champ(jm, 1, 31), "mois": _champ(mois, 1, 12),
            "js": dow, "jm_libre": jm == "*", "js_libre": js == "*"}


def correspond(c, t):
    if t.minute not in c["min"] or t.hour not in c["heure"] or t.month not in c["mois"]:
        return False
    jour_sem = (t.weekday() + 1) % 7          # 0 = dimanche, comme cron
    ok_jm, ok_js = t.day in c["jm"], jour_sem in c["js"]
    if c["jm_libre"] or c["js_libre"]:
        return ok_jm and ok_js
    return ok_jm or ok_js


def derniere_occurrence(expr, maintenant, remonter_h):
    """Dernière heure (UTC) prévue par ce cron, au plus `remonter_h` heures en arrière ; None sinon."""
    c = lire_cron(expr)
    t = maintenant.replace(second=0, microsecond=0)
    for _ in range(int(remonter_h * 60) + 1):
        if correspond(c, t):
            return t
        t -= dt.timedelta(minutes=1)
    return None


def est_frequent(expr):
    c = lire_cron(expr)
    return len(c["min"]) >= 4 and len(c["heure"]) == 24


# ---------- lecture des workflows ----------
def horaires_du_yaml(texte):
    """Liste des `cron:` du bloc schedule d'un fichier workflow."""
    res, dans_on, dans_schedule = [], False, False
    for ligne in texte.splitlines():
        brut = ligne.split("#")[0].rstrip()
        if re.match(r"^on\s*:", ligne):
            dans_on = True
            continue
        if dans_on and re.match(r"^\S", ligne) and not ligne.startswith("#"):
            break
        if not dans_on:
            continue
        if re.match(r"^\s{2}schedule\s*:", ligne):
            dans_schedule = True
            continue
        if dans_schedule and re.match(r"^\s{2}\S", ligne) and not re.match(r"^\s{2}-", ligne):
            dans_schedule = False
        if dans_schedule:
            m = re.search(r"cron\s*:\s*(['\"])(.+?)\1", brut)
            if m:
                res.append(m.group(2).strip())
    return res


class GitHub:
    def __init__(self, token):
        self.token = token

    def requete(self, methode, chemin, corps=None, brut=False):
        url = chemin if chemin.startswith("http") else API + chemin
        data = json.dumps(corps).encode() if corps is not None else None
        req = urllib.request.Request(url, data=data, method=methode, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "declencheur", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            contenu = r.read()
        if not contenu:
            return None
        return contenu.decode("utf-8") if brut else json.loads(contenu)

    def branche(self, depot):
        return self.requete("GET", f"/repos/{depot}")["default_branch"]

    def fichiers_workflows(self, depot):
        """{nom de fichier: texte} des workflows du dépôt."""
        liste = self.requete("GET", f"/repos/{depot}/contents/.github/workflows") or []
        res = {}
        for f in liste:
            if f["name"].endswith((".yml", ".yaml")):
                c = self.requete("GET", f"/repos/{depot}/contents/.github/workflows/{f['name']}")
                res[f["name"]] = base64.b64decode(c["content"]).decode("utf-8")
        return res

    def lancements(self, depot, fichier, depuis):
        q = urllib.parse.urlencode({"created": ">=" + depuis.strftime("%Y-%m-%dT%H:%M:%SZ"), "per_page": 100})
        r = self.requete("GET", f"/repos/{depot}/actions/workflows/{fichier}/runs?{q}")
        return [(dt.datetime.strptime(x["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc),
                 x.get("display_title") or x.get("name") or "") for x in (r or {}).get("workflow_runs", [])]

    def declencher(self, depot, fichier, branche, entrees):
        self.requete("POST", f"/repos/{depot}/actions/workflows/{fichier}/dispatches", {"ref": branche, "inputs": entrees})


# ---------- décision ----------
def a_tourne(lancements, depuis, expr, fichier):
    """Un lancement compte s'il date d'après `depuis` et fait la même tâche : son titre (run-name) est
    « cron <cet horaire> » ou « dispatch <tâche de cet horaire> » (mêmes règles que deja_lance.py).
    Une republication ou un aperçu lancé à la main ne compte donc pas."""
    attendu = deja_lance.tache(fichier, expr)
    for t, titre in lancements:
        if t < depuis:
            continue
        if not deja_lance.titre_compte(titre, expr, attendu):
            continue
        return True
    return False


def a_declencher(fichier, horaires, lancements, maintenant):
    """Liste de (horaire, entrées, raison) à déclencher pour ce workflow."""
    res = []
    retard_max = RETARD_MAX_PAR_FICHIER.get(fichier, RETARD_MAX_H)
    entrees = ENTREES.get(fichier, lambda c: {})
    deja = set()
    for expr in horaires:
        if est_frequent(expr):
            if not a_tourne(lancements, maintenant - dt.timedelta(minutes=FENETRE_FREQUENT_MIN), expr, fichier):
                cle = json.dumps(entrees(expr), sort_keys=True)
                if cle not in deja:
                    deja.add(cle)
                    res.append((expr, entrees(expr), f"aucun lancement depuis {FENETRE_FREQUENT_MIN} min"))
            continue
        t = derniere_occurrence(expr, maintenant, retard_max)
        if t is None or maintenant - t < dt.timedelta(minutes=DELAI_MIN):
            continue
        if a_tourne(lancements, deja_lance.debut_fenetre(fichier, t), expr, fichier):
            continue
        cle = json.dumps(entrees(expr), sort_keys=True)
        if cle in deja:
            continue
        deja.add(cle)
        res.append((expr, entrees(expr), f"horaire de {t:%H:%M} UTC manqué"))
    return res


def plus_ancien_necessaire(horaires, maintenant, fichier):
    retard_max = RETARD_MAX_PAR_FICHIER.get(fichier, RETARD_MAX_H)
    return maintenant - dt.timedelta(hours=retard_max, minutes=5)


def passer(gh, depots, maintenant, dry=False, sortie=print):
    """Parcourt les dépôts et déclenche ce qui a été manqué. Renvoie la liste des déclenchements (depot, fichier, entrées, raison)."""
    faits, erreurs = [], []
    for depot in depots:
        try:
            branche = gh.branche(depot)
            fichiers = gh.fichiers_workflows(depot)
        except (urllib.error.URLError, KeyError, ValueError) as e:
            erreurs.append(f"{depot} : lecture impossible ({e})")
            continue
        for fichier, texte in sorted(fichiers.items()):
            if fichier in FICHIERS_IGNORES:
                continue
            horaires = horaires_du_yaml(texte)
            if not horaires:
                continue
            try:
                lancements = gh.lancements(depot, fichier, plus_ancien_necessaire(horaires, maintenant, fichier))
                for expr, entrees, raison in a_declencher(fichier, horaires, lancements, maintenant):
                    sortie(f"→ {depot}/{fichier} {entrees or ''} ({raison})")
                    if not dry:
                        gh.declencher(depot, fichier, branche, entrees)
                    faits.append((depot, fichier, entrees, raison))
            except (urllib.error.URLError, ValueError) as e:
                erreurs.append(f"{depot}/{fichier} : {e}")
    if not faits:
        sortie("Rien à rattraper : tous les lancements prévus ont eu lieu.")
    for e in erreurs:
        sortie(f"[ERREUR] {e}")
    return faits, erreurs


def alerter(message):
    url = os.environ.get("DISCORD_WEBHOOK_LOGS")
    if not url:
        return
    req = urllib.request.Request(url, data=json.dumps({"content": message[:1900], "allowed_mentions": {"parse": []}}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "declencheur"})
    try:
        urllib.request.urlopen(req, timeout=15)
    except urllib.error.URLError:
        pass


def main(argv):
    token = os.environ.get("GH_TOKEN")
    if not token:
        print("[ERREUR] GH_TOKEN manquant.", file=sys.stderr)
        return 1
    depots = [d.strip() for d in os.environ.get("DECLENCHEUR_DEPOTS", DEPOTS_DEFAUT).split(",") if d.strip()]
    lignes = []
    faits, erreurs = passer(GitHub(token), depots, dt.datetime.now(dt.timezone.utc), dry="--dry" in argv,
                            sortie=lambda s: (print(s), lignes.append(s)))
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume:
        with open(resume, "a", encoding="utf-8") as f:
            f.write("### Chef d'orchestre\n" + "\n".join(f"- {l}" for l in lignes) + "\n")
    if erreurs:
        alerter("⚠️ Chef d'orchestre : " + " | ".join(erreurs))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
