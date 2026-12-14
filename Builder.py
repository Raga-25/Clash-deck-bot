"""
🧱 Constructeur de deck (salon 🧱-deck-builder).

Deux actions (variable ACTION) :
  build      appelée par le Worker Cloudflare quand un joueur clique « Construire » : calcule 3 decks pour son tag, son mode,
             ses cartes à inclure et à exclure, puis remplace le message du joueur (visible par lui seul) par le résultat.
             Variables : TAG, MODE (classe|voie|gdc), INCLURE et EXCLURE (identifiants séparés par des virgules),
             APPLICATION_ID et JETON (jeton de l'interaction Discord, valable 15 minutes).
  catalogue  chaque lundi : liste des cartes rangées par catégorie (deckbuilder_cartes.json, lue par le Worker pour ses menus),
             et message épinglé avec le bouton « Construire un deck » (republié s'il a disparu).
             Variables : CR_API_KEY, DISCORD_BOT_TOKEN, DISCORD_SALON_DECK_BUILDER.

Comment les decks sont choisis :
  1. « éprouvés » : decks réellement joués par les meilleurs joueurs dans ce mode, qui contiennent toutes tes cartes à inclure,
     aucune carte exclue, et que tu possèdes (3 niveaux de retard au plus). Classés par taux de victoire estimé à TES niveaux
     (vrai taux du deck mêlé à l'estimation carte par carte, synergies comprises, comme pour l'analyse de deck).
  2. « construits » s'il en manque : tes cartes complétées une à une par les meilleures cartes du mode pour toi, en gardant
     un deck qui tient debout (carte de victoire, sorts, défense au sol et aérienne, élixir raisonnable).
  Les 3 decks proposés ont au moins 3 cartes différentes entre eux.
"""
import json
import os
import sys

import requests

import DeckBot as D

FICHIER_CARTES = os.path.join(D.DOSSIER, "deckbuilder_cartes.json")
FICHIER_ETAT = os.path.join(D.DOSSIER, "deckbuilder_etat.json")
MAX_NIVEAUX = 3                 # une carte à plus de 3 niveaux du max n'entre pas dans un deck proposé
MIN_DIFFERENTES = 3             # deux decks proposés diffèrent d'au moins 3 cartes
NB_DECKS = 3
MIN_PARTIES_EPROUVE = 25        # en dessous, le deck est « peu joué » : estimation fragile
COULEURS = [0x23A55A, 0xF0B232, 0x80848E]

CATEGORIES = [
    ("Conditions de victoire", lambda n: n in D.CARTES_VICTOIRE),
    ("Petits sorts", lambda n: D.SOUS_ROLES.get(n) == "sort_leger"),
    ("Gros sorts et sorts spéciaux", lambda n: D.role(n) == "sort"),
    ("Bâtiments", lambda n: D.role(n) == "batiment"),
    ("Champions", lambda n: n in D.CHAMPIONS),
    ("Troupes à distance", lambda n: D.SOUS_ROLES.get(n) == "distance"),
    ("Troupes volantes", lambda n: D.SOUS_ROLES.get(n) == "volant"),
    ("Corps à corps", lambda n: D.SOUS_ROLES.get(n) == "melee"),
    ("Nuées et petites troupes", lambda n: D.SOUS_ROLES.get(n) in ("nuee", "petit")),
    ("Autres troupes", lambda n: True),
]


class Refus(Exception):
    """Demande impossible : le message est montré tel quel au joueur."""


# ------------------------------------------------------------------ catalogue des cartes
def categoriser(cartes):
    """cartes : [{id, name, elixirCost}] -> [{nom, cartes: [[id, nom FR, élixir]]}] ; une catégorie de plus de 25 cartes est
    coupée en deux (un menu Discord n'a que 25 choix)."""
    rangs = {nom: [] for nom, _ in CATEGORIES}
    for c in cartes:
        n = c.get("name") or ""
        for nom, test in CATEGORIES:
            if test(n):
                rangs[nom].append([c["id"], D.nom_fr(n), c.get("elixirCost")])
                break
    res = []
    for nom, _ in CATEGORIES:
        lst = sorted(rangs[nom], key=lambda x: D.sans_accents(x[1]))
        if not lst:
            continue
        if len(lst) <= 25:
            res.append({"nom": nom, "cartes": lst})
        else:
            for k in range(0, len(lst), 25):
                part = lst[k:k + 25]
                res.append({"nom": f"{nom} ({part[0][1][0].upper()} à {part[-1][1][0].upper()})", "cartes": part})
    return res


def ecrire_json(chemin, d):
    with open(chemin + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(chemin + ".tmp", chemin)


def identifiant_salon(valeur):
    """Identifiant du salon : accepte l'identifiant lui-même, ou l'adresse d'un webhook du salon (on lui demande son salon)."""
    v = str(valeur or "").strip()
    if "/webhooks/" in v:
        try:
            r = requests.get(v.split("?")[0], timeout=15)
            if r.status_code == 200 and r.json().get("channel_id"):
                return str(r.json()["channel_id"])
        except (requests.RequestException, ValueError) as e:
            print(f"[ATTENTION] Webhook illisible : {e}", file=sys.stderr)
        return ""
    return "".join(ch for ch in v if ch.isdigit())          # espaces, retour à la ligne… retirés


def message_epingle():
    return {
        "embeds": [{"title": "🧱 Constructeur de deck", "color": 0xF0B232,
                    "description": "Choisis ton nom, le mode de jeu, les cartes que tu veux et celles que tu ne veux pas : "
                                   "le bot construit les 3 meilleurs decks **pour tes niveaux de cartes**, avec leur taux "
                                   "de victoire estimé et un bouton pour les copier dans le jeu.\n\n"
                                   "La réponse est visible par toi seul."}],
        "components": [{"type": 1, "components": [{"type": 2, "style": 3, "label": "Construire un deck", "emoji": {"name": "🛠️"},
                                                   "custom_id": "db:start"}]}],
    }


def catalogue():
    donnees = D.api_get("/cards") or {}
    cartes = [c for c in donnees.get("items") or [] if c.get("id")]
    if not cartes:
        print("[ERREUR] Liste des cartes illisible.", file=sys.stderr)
        sys.exit(1)
    cats = categoriser(cartes)
    ecrire_json(FICHIER_CARTES, {"maj": D.maintenant_utc().isoformat(), "categories": cats})
    print(f"Catalogue : {len(cartes)} cartes en {len(cats)} catégories.")
    salon = identifiant_salon(os.environ.get("DISCORD_SALON_DECK_BUILDER", ""))
    if not salon or not D.BOT_TOKEN:
        print("[ATTENTION] DISCORD_SALON_DECK_BUILDER ou DISCORD_BOT_TOKEN manquant : message épinglé non vérifié.")
        return
    etat = _lire(FICHIER_ETAT)
    mid = etat.get("message_id")
    if mid:
        code, _ = D.discord("PATCH", f"/channels/{salon}/messages/{mid}", json=message_epingle())
        if code == 200:
            print("Message du constructeur à jour.")
            return
        print(f"Message du constructeur introuvable (code {code}) : nouvelle publication.")
    code, m = D.discord("POST", f"/channels/{salon}/messages", json=message_epingle())
    if code not in (200, 201) or not m:
        raison = {404: "salon introuvable : l'identifiant du secret DISCORD_SALON_DECK_BUILDER n'est pas celui d'un salon "
                       "(identifiant du serveur ou d'un message copié à la place ?), ou le bot n'est pas sur ce serveur",
                  403: "le bot n'a pas le droit de voir ce salon ou d'y écrire (permissions du salon)"}.get(code, "voir le détail")
        print(f"[ERREUR] Publication impossible dans le salon {salon[:4]}…{salon[-3:]} ({len(salon)} chiffres), code {code} : "
              f"{raison}. Réponse de Discord : {str(m)[:200]}", file=sys.stderr)
        sys.exit(1)
    etat["message_id"] = m["id"]
    ecrire_json(FICHIER_ETAT, etat)
    code, _ = D.discord("PUT", f"/channels/{salon}/pins/{m['id']}")
    if code not in (200, 204):
        print(f"[ATTENTION] Message publié mais pas épinglé (code {code}) : donne au bot la permission « Épingler des messages », "
              "ou épingle-le à la main.")
    print("Message du constructeur publié.")


def _lire(chemin):
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ calcul des decks
def decks_du_mode(mode):
    decks = {}
    for jour in D.charger_decks()["days"].values():
        for cle, (g, w) in (jour.get(mode) or {}).items():
            e = decks.setdefault(cle, [0, 0])
            e[0] += g
            e[1] += w
    return decks


def possede(c, profil, inclure):
    return c in profil and (D.manque(profil[c]) <= MAX_NIVEAUX or c in inclure)


def assez_different(cartes, choisis):
    return all(len(set(cartes) - set(d["cartes"])) >= MIN_DIFFERENTES for d in choisis)


def eprouves(mode, profil, stats, p0, inclure, exclure, choisis, nb):
    res = []
    cands = []
    for cle, (g, w) in decks_du_mode(mode).items():
        if g < D.MIN_PARTIES_DECK:
            continue
        cartes = [int(x) for x in cle.split(",")]
        s = set(cartes)
        if not set(inclure) <= s or s & set(exclure):
            continue
        if not all(possede(c, profil, inclure) for c in cartes) or not D.deck_coherent(cartes, stats):
            continue
        est = D.note_deck(cartes, stats, p0, profil)
        wr, _ = D.winrate_retenu(cartes, est, {"type": "exact", "g": g, "w": w}, stats, p0, profil)
        cands.append({"cartes": cartes, "wr": wr, "g": g, "w": w, "type": "eprouve"})
    for d in sorted(cands, key=lambda d: -d["wr"]):
        if len(res) >= nb:
            break
        if assez_different(d["cartes"], choisis + res):
            res.append(d)
    return res


def _peut_ajouter(deck, c, stats):
    n = stats[c]["name"]
    noms = [stats[x]["name"] for x in deck]
    if D.role(n) == "sort" and sum(1 for x in noms if D.role(x) == "sort") >= 3:
        return False
    if D.role(n) == "batiment" and sum(1 for x in noms if D.role(x) == "batiment") >= 2:
        return False
    if n in D.CARTES_VICTOIRE and sum(1 for x in noms if x in D.CARTES_VICTOIRE) >= 2:
        return False
    if n in D.CHAMPIONS and any(x in D.CHAMPIONS for x in noms):
        return False
    return True


GRAVES = {"victoire", "sorts0", "sorts4", "sol", "elixir"}
AIR = {"air_fragile", "air_peu", "air_cible", "air_zone"}
PRUDENCE_CONSTRUIT = 0.5


def construit(profil, stats, p0, inclure, exclure, interdites=()):
    """Tes cartes complétées une à une par la meilleure carte pour toi, en respectant la structure d'un deck."""
    pool = [c for c in profil if c in stats and stats[c]["games"] >= D.MIN_PARTIES_CARTE and c not in exclure
            and c not in interdites and possede(c, profil, inclure)]
    deck = [c for c in inclure if c in stats]
    if len(deck) < len(inclure):
        return None

    def meilleure(filtre):
        cands = [c for c in pool if c not in deck and filtre(stats[c]["name"]) and _peut_ajouter(deck, c, stats)]
        return max(cands, key=lambda c: D.note_deck(deck + [c], stats, p0, profil)) if cands else None

    besoins = [lambda n: n in D.CARTES_VICTOIRE, lambda n: D.SOUS_ROLES.get(n) == "sort_leger",
               lambda n: D.SOUS_ROLES.get(n) == "sort_degats", lambda n: n in D.ZONE_AIR or n in D.CIBLE_AIR]
    for filtre in besoins:
        if len(deck) < 8 and not any(filtre(stats[c]["name"]) for c in deck):
            c = meilleure(filtre)
            if c:
                deck.append(c)
    while len(deck) < 8:
        c = meilleure(lambda n: True)
        if c is None:
            return None
        deck.append(c)
    # derniers réglages : on remplace une carte ajoutée par le bot tant que ça corrige une faiblesse (grave d'abord, puis la défense aérienne)
    def penalite(d):
        pb = D.problemes_structure(d, stats)
        return 10 * len(pb & GRAVES) + (0 if D.deck_coherent(d, stats) else 10) + len(pb & AIR)

    for _ in range(4):
        actuelle = penalite(deck)
        if actuelle == 0:
            break
        mieux = None
        for i in [i for i, c in enumerate(deck) if c not in inclure]:
            for c in pool:
                if c in deck:
                    continue
                essai = deck[:i] + [c] + deck[i + 1:]
                cle = (penalite(essai), -D.note_deck(essai, stats, p0, profil))
                if mieux is None or cle < mieux[0]:
                    mieux = (cle, essai)
        if not mieux or mieux[0][0] >= actuelle:
            break
        deck = mieux[1]
    if D.problemes_structure(deck, stats) & GRAVES or not D.deck_coherent(deck, stats):
        return None
    # pas de vrai taux mesuré pour un deck construit : l'estimation carte par carte est ramenée à moitié vers la moyenne
    note = D.note_deck(deck, stats, p0, profil)
    return {"cartes": deck, "wr": p0 + PRUDENCE_CONSTRUIT * (note - p0), "g": 0, "w": 0, "type": "construit"}


def construire(mode, tag, inclure, exclure):
    data, _ = D.donnees_du_mode(mode)
    if data is None:
        raise Refus(f"Je n'arrive pas à lire les meilleurs joueurs du mode {D.MODES[mode]['nom']} pour le moment. Réessaie plus tard.")
    stats, p0, combats = D.stats_cartes(data)
    if combats < D.MIN_COMBATS_MODE:
        raise Refus(f"Pas assez de combats récents en {D.MODES[mode]['nom']} ({combats}) pour construire un deck fiable.")
    D.definir_synergies(mode)
    p = D.api_get(f"/players/{D.enc(tag)}")
    if not p or not p.get("cards"):
        raise Refus(f"Je ne trouve pas le profil du joueur {tag}.")
    profil = {c["id"]: c for c in p["cards"]}
    absentes = [c for c in inclure if c not in profil]
    if absentes:
        noms = ", ".join(D.nom_fr(stats[c]["name"]) if c in stats else str(c) for c in absentes)
        raise Refus(f"Tu n'as pas encore : {noms}. Retire-la de tes cartes à inclure.")
    choisis = eprouves(mode, profil, stats, p0, inclure, exclure, [], NB_DECKS)
    interdites = set()
    essais = 0
    while len(choisis) < NB_DECKS and essais < 6:
        essais += 1
        d = construit(profil, stats, p0, inclure, exclure, interdites)
        if d is None:
            break
        ajoutees = [c for c in d["cartes"] if c not in inclure]
        if assez_different(d["cartes"], choisis):
            choisis.append(d)
        # variante suivante : sans la carte de victoire choisie par le bot (ou sans sa meilleure carte ajoutée)
        vict = [c for c in ajoutees if stats[c]["name"] in D.CARTES_VICTOIRE]
        interdites.add((vict or ajoutees or [None])[0])
    if not choisis:
        raise Refus("Aucun deck possible avec ces choix : essaie avec moins de cartes à inclure ou à exclure.")
    return choisis, stats, profil


# ------------------------------------------------------------------ réponse Discord
def presenter(decks, mode, stats, profil, nom_joueur, inclure, exclure):
    import CartesImage as images_cartes
    nom = lambda c: D.nom_fr(stats[c]["name"]) if c in stats else str(c)     # noqa: E731
    embeds, boutons, pieces = [], [], {}
    for k, d in enumerate(decks):
        mv = D.meilleure_version(d["cartes"], {}, profil, stats, mode)
        slots = [mv["slots"].get(c, 0) for c in d["cartes"]]
        lien = D.lien_deck_ordonne(d["cartes"], slots, None, stats, profil)
        arch = D.archetype([(stats[c]["name"], stats[c]["elixir"]) for c in d["cartes"] if c in stats])
        titre = f"{k + 1} · Deck {D.nom_fr(arch)}" if arch != "Autre" else f"{k + 1} · Deck sans carte de victoire classique"
        el = D.elixir_moyen(d["cartes"], stats, profil)
        lignes = [f"Élixir **{el:.1f}** · **{100 * d['wr']:.0f} %** de victoires estimées à tes niveaux".replace(".", ",", 1)]
        if d["type"] == "eprouve":
            lignes.append(f"✅ Éprouvé : {d['g']} parties chez les meilleurs joueurs" + (" (peu joué : estimation fragile)" if d["g"] < MIN_PARTIES_EPROUVE else ""))
        else:
            lignes.append("🔧 Construit par le bot autour de tes cartes : estimation fragile")
        if mv["evo"] or mv["hero"]:
            lignes.append("✨ " + " · ".join(x for x in (("Évolutions : " + ", ".join(nom(c) for c in mv["evo"])) if mv["evo"] else "",
                                                       ("Héros : " + ", ".join(nom(c) for c in mv["hero"])) if mv["hero"] else "") if x))
        retard = [(c, D.manque(profil[c])) for c in d["cartes"] if c in profil and D.manque(profil[c]) >= 2]
        for c, m in sorted(retard, key=lambda x: -x[1])[:3]:
            lignes.append(f"🟠 {nom(c)} : il te manque {m} niveau{'x' if m > 1 else ''}")
        syn = D.lignes_synergie(d["cartes"], D._SYN["data"], mode, nom)
        if syn and syn[0].startswith("✨"):
            lignes.append(syn[0].split(" (")[0])
        e = {"title": titre, "color": COULEURS[k % len(COULEURS)], "description": "\n".join(lignes)}
        try:
            images_cartes.charger_catalogue(D.api_get)
            png = images_cartes.bande([{"id": c, "forme": {1: "e", 2: "h"}.get(mv["slots"].get(c, 0), "n"),
                                        "niveau": D.niveau_jeu(profil[c]) if c in profil else None} for c in d["cartes"]], avec_niveau=True)
        except Exception as ex:                                  # une image ratée ne bloque pas la réponse
            print(f"[Image] {ex}", file=sys.stderr)
            png = None
        if png:
            fichier = f"deck{k + 1}.png"
            pieces[fichier] = png
            e["image"] = {"url": f"attachment://{fichier}"}
        embeds.append(e)
        boutons.append({"type": 2, "style": 5, "label": f"Copier le deck {k + 1}", "url": lien})
    entete = f"**{nom_joueur}** · {D.MODES[mode]['nom']}"
    if inclure:
        entete += "\n🟢 Avec : " + ", ".join(nom(c) for c in inclure)
    if exclure:
        entete += "\n🔴 Sans : " + ", ".join(nom(c) for c in exclure)
    composants = [{"type": 1, "components": boutons},
                  {"type": 1, "components": [{"type": 2, "style": 2, "label": "Nouveau deck", "custom_id": "db:start"}]}]
    return {"content": entete, "embeds": embeds, "components": composants, "attachments": []}, pieces


def modifier_message(app_id, jeton, corps, pieces=None):
    url = f"{D.DISCORD_API}/webhooks/{app_id}/{jeton}/messages/@original"
    if pieces:
        corps = dict(corps, attachments=[{"id": k, "filename": n} for k, n in enumerate(pieces)])
        fichiers = {f"files[{k}]": (n, o, "image/png") for k, (n, o) in enumerate(pieces.items())}
        r = requests.patch(url, data={"payload_json": json.dumps(corps)}, files=fichiers, timeout=30)
        if r.status_code == 200:
            return True
        print(f"[ERREUR] Réponse avec images refusée ({r.status_code}) : {r.text[:300]} -> sans images", file=sys.stderr)
        corps = dict(corps, embeds=[{k: v for k, v in e.items() if k != "image"} for e in corps["embeds"]], attachments=[])
    r = requests.patch(url, json=corps, timeout=30)
    if r.status_code != 200:
        print(f"[ERREUR] Discord {r.status_code} : {r.text[:300]}", file=sys.stderr)
    return r.status_code == 200


def ids(texte):
    return [int(x) for x in str(texte or "").replace(";", ",").split(",") if x.strip().isdigit()]


def build():
    app_id, jeton = os.environ.get("APPLICATION_ID"), os.environ.get("JETON")
    tag = "#" + os.environ.get("TAG", "").strip().lstrip("#").upper().replace("O", "0")
    mode = os.environ.get("MODE", "classe")
    if mode not in D.MODES:
        mode = D.MODE_PAR_DEFAUT
    inclure, exclure = ids(os.environ.get("INCLURE")), ids(os.environ.get("EXCLURE"))
    if not app_id or not jeton:
        print("[ERREUR] APPLICATION_ID ou JETON manquant.", file=sys.stderr)
        sys.exit(1)
    try:
        decks, stats, profil = construire(mode, tag, inclure, exclure)
        p = D.api_get(f"/players/{D.enc(tag)}") or {}
        corps, pieces = presenter(decks, mode, stats, profil, p.get("name", tag), inclure, exclure)
    except Refus as e:
        modifier_message(app_id, jeton, {"content": f"⚠️ {e}", "embeds": [], "attachments": [],
                                         "components": [{"type": 1, "components": [{"type": 2, "style": 2, "label": "Recommencer", "custom_id": "db:start"}]}]})
        print(f"Demande refusée : {e}")
        return
    except Exception as e:
        modifier_message(app_id, jeton, {"content": "❌ Le calcul a échoué. Réessaie dans quelques minutes.", "embeds": [], "components": [], "attachments": []})
        raise
    if not modifier_message(app_id, jeton, corps, pieces):
        sys.exit(1)
    print(f"[SUCCESS] {len(decks)} deck(s) envoyé(s) pour {tag} en {mode}.")


if __name__ == "__main__":
    (catalogue if os.environ.get("ACTION") == "catalogue" else build)()
