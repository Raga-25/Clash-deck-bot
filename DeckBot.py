"""Bot d'analyse de deck : un joueur colle son deck dans un salon Discord, le bot répond avec une
évaluation et des améliorations possibles.

Utilisation dans le salon (le « !deck » est facultatif : coller directement le lien suffit ; « !aide » affiche les consignes) :
    !deck gdc <lien du deck>        (guerre de clan)
    !deck classe <lien du deck>     (classé = Parcours des légendes)
    !deck voie <lien du deck>       (voie des trophées)
Le lien est celui que donne le jeu en appuyant sur « Copier le deck » (il contient aussi le tag du joueur :
le bot en déduit le niveau de ses cartes).

Trois modes de lancement (voir deckbot.yml) :
  python DeckBot.py repondre   lit le salon, répond aux nouvelles demandes (toutes les 5 minutes)
  python DeckBot.py collect    enregistre les stats des cartes chez les meilleurs joueurs (toutes les 6 heures)
  python DeckBot.py synergies  calcule synergies.json à partir de data_paires.json (chaque lundi)

Variables d'environnement :
  CR_API_KEY          clé API Clash Royale (liée à l'IP du proxy RoyaleAPI)
  DISCORD_BOT_TOKEN   jeton du bot Discord (repondre)
  DISCORD_CHANNEL_ID  identifiant du salon où le bot répond (repondre)
  DECKBOT_DIR         (facultatif) dossier des fichiers de données
"""
import os
import re
import sys
import json
import random
import math
import time
import unicodedata
import datetime
import requests
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

try:
    import CartesImage as images_cartes   # image des 8 cartes (facultative)
except ImportError:                       # fichier absent : on reste en texte
    images_cartes = None
    print("[Image] CartesImage.py introuvable : pas d'image.", file=sys.stderr)

# ========================
# 🔹 Réglages
# ========================
API_KEY = os.environ.get("CR_API_KEY")
BOT_TOKEN = os.environ.get("DISCORD_BOT_TOKEN")
CHANNEL_ID = os.environ.get("DISCORD_CHANNEL_ID")
DOSSIER = os.environ.get("DECKBOT_DIR", ".")
API_BASE = "https://proxy.royaleapi.dev/v1"
DISCORD_API = "https://discord.com/api/v10"

NB_JOUEURS = 150                   # joueurs lus pour la voie des trophées (classement)
NB_JOUEURS_CLASSE = 450            # joueurs lus pour le classé (Parcours des légendes) : plus de combats par deck
NB_CLANS = 60                      # meilleurs clans de guerre dont on lit les membres (≈ 3 000 joueurs)
LOCALISATION_FRANCE = 57000087     # classement de secours (France)

MODES = {
    "gdc": {"nom": "Guerre de clan", "fichier": "data_gdc.json", "jours": 21,
            "types": {"riverRacePvP", "riverRaceDuel", "riverRaceDuelColosseum"}},
    "classe": {"nom": "Classé (Parcours des légendes)", "fichier": "data_classe.json", "jours": 10,
               "types": {"pathOfLegend"}},
    "voie": {"nom": "Voie des trophées", "fichier": "data_voie.json", "jours": 10,
             "types": {"PvP"}},
}
ALIAS = {
    "gdc": "gdc", "guerre": "gdc", "war": "gdc",
    "classe": "classe", "ranked": "classe", "parcours": "classe", "pol": "classe", "legendes": "classe",
    "voie": "voie", "trophees": "voie", "ladder": "voie", "route": "voie",
}
MODE_PAR_DEFAUT = "classe"
TT_DEFAUT = 159000000                # tour par défaut dans le lien de copie

MIN_COMBATS_MODE = 300             # en dessous, pas assez de données pour évaluer ce mode
MIN_PARTIES_CARTE = 100            # une carte doit avoir au moins 100 parties pour être jugée
LISSAGE = 100                      # lissage du winrate des cartes
MAX_NIVEAUX_MANQUANTS = 3          # on ne conseille pas une carte à plus de 3 niveaux du max
NB_CHANGEMENTS = 2                 # au plus 2 cartes changées
GAIN_MINIMUM = 0.008               # gain estimé minimum (0,8 point) pour remplacer une carte très sous-niveau
EVO_PERTE = 0.01                 # retirer une carte en évolution coûte 1 point d'estimation du deck : il faut que le deck soit vraiment mieux
GAIN_MINIMUM_NIVEAU_OK = 0.015     # pour remplacer une carte correctement montée : gain de 1,5 point sur le deck.
# Mesuré le 12/12/2026 sur 37 decks joués plus de 150 fois en Classé : l'estimation à partir des cartes se trompe de 3,5 points
# en moyenne (dont 2,5 de hasard d'échantillon). Un gain estimé de 0,5 point était donc invérifiable : on ne propose plus que
# des changements nettement au-dessus de cette erreur.
GAIN_MINIMUM_DECK_CONNU = 0.025    # deck déjà joué au moins 150 fois chez les meilleurs : son vrai winrate est connu, il faut encore plus
MIN_PARTIES_DECK_CONNU = 150
MIN_PARTIES_REEL = 100             # à partir de 100 parties du deck exact, son vrai winrate entre dans le winrate affiché
POIDS_ESTIMATION = 400             # l'estimation à partir des cartes « vaut » environ 400 parties réelles (erreur ≈ 2,5 points)
BONUS_FAIBLESSE = 0.004            # une faiblesse de structure corrigée (ex. défense aérienne fragile) vaut 0,4 point sur la note du deck
PENALITE_NIVEAU = 0.008            # estimation : -0,8 point par niveau manquant et par carte (avant moyenne sur 8 cartes)
PENALITE_NIVEAU_EXTRA = 0.006      # en plus, -0,6 point par niveau manquant au-delà de 4 (une carte très sous-niveau s'effondre)
NIVEAUX_MANQUANTS_ALERTE = 4       # une carte à 4 niveaux ou plus du max est signalée « à monter »
AGE_MAX_DEMANDE_H = 12             # on ignore les demandes plus vieilles que 12 h
MAX_DEMANDES_PAR_PASSAGE = 5

# Synergies entre paires de cartes (comptées pendant la collecte, calculées chaque semaine)
FICHIER_PAIRES = "data_paires.json"
FICHIER_SYNERGIES = "synergies.json"
FICHIER_DECKS = "data_decks.json"      # decks complets des meilleurs joueurs (classé et voie) : parties et victoires par jour
FENETRE_DECKS_JOURS = 10
MIN_PARTIES_DECK = 10                  # un deck doit avoir au moins 10 parties pour être proposé
MIN_CARTES_COMMUNES = 5                # et partager au moins 5 cartes avec le tien
FENETRE_PAIRES_JOURS = 21          # les paires des 21 derniers jours comptent
MIN_PARTIES_PAIRE = 150            # une paire doit avoir au moins 150 parties (tous modes) pour compter
MIN_PARTIES_PAIRE_MODE = 40        # pour avoir sa propre valeur dans un mode
LISSAGE_SYNERGIE = 300             # valeur de secours : le lissage réel est mesuré à chaque calcul (voir lissage_mesure)
LISSAGES_TESTES = (50, 100, 200, 300, 500, 800, 1200, 2000, 3000)
Z_CITATION = 4.0                   # une paire n'est citée que si son écart dépasse nettement le hasard : 4 erreurs-types, car on teste environ 2 000 paires
COMBATS_METHODE_DECK = 40000       # combats enregistrés avec la « force attendue du deck » avant d'utiliser le calcul corrigé
POIDS_SYNERGIE = 0.1               # poids de la synergie dans l'estimation d'un deck. Réduit de 0,25 à 0,1 le 12/12/2026 : testées sur
                                   # des jours non utilisés pour les calculer, les synergies n'amélioraient pas l'estimation de façon mesurable.
PLAFOND_PAIRE = 0.03               # une paire ne compte jamais pour plus de 3 points
PLAFOND_BONUS = 0.03               # et la synergie totale d'un deck ne dépasse pas 3 points
MIN_PARTIES_PAIRE_FORME = 80       # une paire « avec formes » (ex. Chevalier héros + Mega Chevalier évo) : au moins 80 parties (tous modes)
MIN_PARTIES_PAIRE_FORME_MODE = 30  # et 30 parties pour avoir sa propre valeur dans un mode
MIN_PARTIES_HORS_PAIRE_FORME = 20  # parties de chaque variante hors de la paire pour juger l'écart
MIN_PARTIES_DECK_FORME = 15        # un deck avec ses formes exactes (mêmes évolutions / héros) : au moins 15 parties pour être cité
SEUIL_CITATION = 0.01              # une paire n'est citée que si elle pèse au moins 1 point (après lissage) et dépasse le hasard (Z_CITATION)

CARTES_VICTOIRE = {
    "Hog Rider", "Royal Hogs", "Royal Giant", "Giant", "Goblin Giant", "Elixir Golem",
    "Golem", "Electro Giant", "Lava Hound", "Balloon", "Ram Rider", "Battle Ram",
    "Graveyard", "Goblin Barrel", "Skeleton Barrel", "Miner", "Mortar", "X-Bow",
    "Sparky", "Goblin Drill", "Rune Giant", "Three Musketeers",
}
SORTS = {
    "Fireball", "Arrows", "Zap", "The Log", "Poison", "Lightning", "Rocket", "Tornado", "Freeze",
    "Rage", "Clone", "Earthquake", "Giant Snowball", "Barbarian Barrel", "Goblin Curse",
    "Royal Delivery", "Void", "Mirror", "Vines",
}
BATIMENTS = {
    "Cannon", "Tesla", "Inferno Tower", "Bomb Tower", "Barbarian Hut", "Goblin Hut", "Tombstone",
    "Furnace", "Elixir Collector", "Goblin Cage",
}

# Cartes capables de toucher les airs (troupes, bâtiments, sorts) : un deck en a besoin d'au moins 2
ANTI_AIR = {
    "Musketeer", "Archers", "Mega Minion", "Minions", "Minion Horde", "Bats", "Baby Dragon", "Inferno Dragon",
    "Electro Dragon", "Electro Wizard", "Wizard", "Witch", "Ice Wizard", "Princess", "Dart Goblin", "Flying Machine",
    "Hunter", "Executioner", "Tesla", "Inferno Tower", "Firecracker", "Magic Archer", "Night Witch",
    "Three Musketeers", "Spear Goblins", "Goblin Gang", "Zappies", "Archer Queen", "Little Prince", "Phoenix",
    "Skeleton Dragons", "Mother Witch",
    "Fireball", "Arrows", "Zap", "Lightning", "Poison", "Giant Snowball", "Void",
}
MIN_ANTI_AIR = 2

# Noms français des cartes (l'API ne les donne qu'en anglais).
# Une carte absente de cette liste s'affiche en anglais : ajoute-la ici si besoin.
NOMS_FR = {
    "Knight": "Chevalier", "Archers": "Archères", "Goblins": "Gobelins", "Giant": "Géant",
    "P.E.K.K.A": "P.E.K.K.A", "Minions": "Gargouilles", "Balloon": "Ballon", "Witch": "Sorcière",
    "Barbarians": "Barbares", "Golem": "Golem", "Skeletons": "Squelettes", "Valkyrie": "Valkyrie",
    "Skeleton Army": "Armée de squelettes", "Bomber": "Bombardier", "Musketeer": "Mousquetaire",
    "Baby Dragon": "Bébé dragon", "Prince": "Prince", "Wizard": "Sorcier",
    "Mini P.E.K.K.A": "Mini P.E.K.K.A", "Spear Goblins": "Gobelins à lances",
    "Giant Skeleton": "Squelette géant", "Hog Rider": "Chevaucheur de cochon",
    "Minion Horde": "Horde de gargouilles", "Ice Wizard": "Sorcier de glace",
    "Royal Giant": "Géant royal", "Guards": "Gardes", "Princess": "Princesse",
    "Dark Prince": "Prince des ténèbres", "Three Musketeers": "Trois Mousquetaires",
    "Lava Hound": "Molosse de lave", "Ice Spirit": "Esprit de glace", "Fire Spirit": "Esprit de feu",
    "Miner": "Mineur", "Sparky": "Zappy", "Bowler": "Bouliste", "Lumberjack": "Bûcheron",
    "Battle Ram": "Bélier de combat", "Inferno Dragon": "Dragon infernal", "Ice Golem": "Golem de glace",
    "Mega Minion": "Méga gargouille", "Dart Goblin": "Gobelin à sarbacane",
    "Goblin Gang": "Bande de gobelins", "Electro Wizard": "Électro-sorcier",
    "Elite Barbarians": "Barbares d'élite", "Hunter": "Chasseur", "Executioner": "Bourreau",
    "Bandit": "Bandit", "Royal Recruits": "Recrues royales", "Night Witch": "Sorcière de la nuit",
    "Bats": "Chauves-souris", "Royal Ghost": "Fantôme royal", "Ram Rider": "Chevaucheur de bélier",
    "Zappies": "Zappies", "Rascals": "Garnements", "Cannon Cart": "Chariot canon",
    "Mega Knight": "Méga chevalier", "Skeleton Barrel": "Tonneau de squelettes",
    "Flying Machine": "Machine volante", "Wall Breakers": "Sapeurs",
    "Royal Hogs": "Cochons royaux", "Goblin Giant": "Géant gobelin", "Fisherman": "Pêcheur",
    "Magic Archer": "Archer magique", "Electro Dragon": "Dragon électrique",
    "Firecracker": "Artificière", "Mighty Miner": "Mineur puissant", "Elixir Golem": "Golem d'élixir",
    "Battle Healer": "Guérisseuse de combat", "Skeleton King": "Roi squelette",
    "Archer Queen": "Reine des archères", "Golden Knight": "Chevalier doré", "Monk": "Moine",
    "Skeleton Dragons": "Dragons squelettes", "Mother Witch": "Sorcière mère",
    "Electro Spirit": "Esprit électrique", "Electro Giant": "Géant électrique", "Phoenix": "Phénix",
    "Little Prince": "Petit prince", "Goblin Demolisher": "Démolisseur gobelin",
    "Goblin Machine": "Machine gobelin", "Suspicious Bush": "Buisson suspect",
    "Rune Giant": "Géant des runes", "Berserker": "Berserker", "Boss Bandit": "Boss bandit",
    "Spirit Empress": "Impératrice des esprits", "Vines": "Lianes", "Cannon": "Canon",
    "Mortar": "Mortier", "Tesla": "Tesla", "Inferno Tower": "Tour infernale",
    "Bomb Tower": "Tour à bombes", "Barbarian Hut": "Hutte de barbares",
    "Goblin Hut": "Hutte de gobelins", "Tombstone": "Pierre tombale", "Furnace": "Fournaise",
    "X-Bow": "Arbalète", "Elixir Collector": "Pompe à élixir", "Goblin Cage": "Cage à gobelin",
    "Goblin Drill": "Foreuse à gobelins", "Fireball": "Boule de feu", "Arrows": "Flèches",
    "Rage": "Rage", "Rocket": "Roquette", "Goblin Barrel": "Tonneau à gobelins", "Freeze": "Gel",
    "Mirror": "Miroir", "Lightning": "Foudre", "Zap": "Zap", "Poison": "Poison",
    "Graveyard": "Cimetière", "The Log": "La Bûche", "Tornado": "Tornade", "Clone": "Clone",
    "Earthquake": "Séisme", "Barbarian Barrel": "Tonneau de barbares",
    "Heal Spirit": "Esprit guérisseur", "Giant Snowball": "Boule de neige géante",
    "Royal Delivery": "Livraison royale", "Void": "Néant", "Goblin Curse": "Malédiction gobelin", "Goblinstein": "Goblinstein",
}


def nom_fr(nom):
    return NOMS_FR.get(nom, nom)


session = requests.Session()
session.headers.update({"Authorization": f"Bearer {API_KEY}", "Accept": "application/json"})


def maintenant_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def enc(tag):
    return tag.replace("#", "%23")


def sans_accents(texte):
    return "".join(c for c in unicodedata.normalize("NFD", texte) if unicodedata.category(c) != "Mn").lower()


# ========================
# 🔹 API Clash Royale
# ========================
def api_get(path, params=None, tentatives=3):
    """GET sur l'API (via le proxy). Renvoie le JSON, ou None en cas d'échec."""
    for essai in range(tentatives):
        try:
            r = session.get(f"{API_BASE}{path}", params=params, timeout=20)
        except requests.RequestException as e:
            print(f"[API réseau] {path} : {e}", file=sys.stderr)
            time.sleep(2)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 * (essai + 1))
            continue
        print(f"[API {r.status_code}] {path}", file=sys.stderr)
        return None
    return None


def _joueurs_a_lire_base(mode):
    """Tags des joueurs dont on lit les combats, pour un mode (classements)."""
    if mode == "gdc":
        chemins = ["/locations/global/rankings/clanwars", f"/locations/{LOCALISATION_FRANCE}/rankings/clanwars"]
        clans = []
        for chemin in chemins:
            data = api_get(chemin, {"limit": NB_CLANS})
            clans = [it["tag"] for it in ((data or {}).get("items") or []) if it.get("tag")]
            if clans:
                break

        def membres(tag):
            data = api_get(f"/clans/{enc(tag)}/members")
            return [m["tag"] for m in ((data or {}).get("items") or []) if m.get("tag")]

        with ThreadPoolExecutor(max_workers=10) as ex:
            listes = list(ex.map(membres, clans))
        vus, res = set(), []
        for liste in listes:
            for t in liste:
                if t not in vus:
                    vus.add(t)
                    res.append(t)
        return res
    if mode == "classe":
        m1 = maintenant_utc().replace(day=1) - datetime.timedelta(days=1)
        m2 = m1.replace(day=1) - datetime.timedelta(days=1)
        chemins = [f"/locations/global/pathoflegend/{m1:%Y-%m}/rankings/players",
                   f"/locations/{LOCALISATION_FRANCE}/pathoflegend/players",
                   f"/locations/global/pathoflegend/{m2:%Y-%m}/rankings/players"]
    else:
        # classements par trophées ; s'ils sont indisponibles, on prend les meilleurs du Parcours des légendes
        m1 = maintenant_utc().replace(day=1) - datetime.timedelta(days=1)
        chemins = ["/locations/global/rankings/players", f"/locations/{LOCALISATION_FRANCE}/rankings/players",
                   f"/locations/global/pathoflegend/{m1:%Y-%m}/rankings/players",
                   f"/locations/{LOCALISATION_FRANCE}/pathoflegend/players"]
    for chemin in chemins:
        print(f"[{mode}] essai du classement {chemin}", file=sys.stderr)
        data = api_get(chemin, {"limit": NB_JOUEURS_CLASSE if mode == "classe" else NB_JOUEURS})
        items = (data or {}).get("items") or []
        if items:
            return [it["tag"] for it in items if it.get("tag")]
    return []


# ========================
# 🔹 Données stockées (stats par carte)
# ========================
def chemin_donnees(mode):
    return os.path.join(DOSSIER, MODES[mode]["fichier"])


def charger_donnees(mode, strict=False):
    chemin = chemin_donnees(mode)
    vide = {"version": 1, "last": {}, "cards": {}, "days": {}}
    if not os.path.exists(chemin):
        return vide
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        print(f"[ERREUR] Fichier illisible ({chemin}) : {e}", file=sys.stderr)
        if strict:
            sys.exit(1)
        return vide
    for cle, defaut in (("last", {}), ("cards", {}), ("days", {})):
        data.setdefault(cle, defaut)
    return data


def sauver_donnees(mode, data):
    chemin = chemin_donnees(mode)
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    os.replace(tmp, chemin)


NB_CLANS_VOIE = 60                 # clans de France dont on prend des membres pour la voie des trophées
NB_JOUEURS_VOIE_PLUS = 350         # joueurs supplémentaires lus pour la voie des trophées
TROPHEES_MIN_VOIE = 6500           # joueurs de la voie : assez de trophées pour des decks sérieux, sans être les tout premiers du Parcours
ACTIF_JOURS_VOIE = 2               # joueurs vus depuis moins de 2 jours (sinon peu de combats récents)


def _vu_depuis_jours(ts):
    try:
        d = datetime.datetime.strptime(str(ts)[:15], "%Y%m%dT%H%M%S").replace(tzinfo=datetime.timezone.utc)
    except (ValueError, TypeError):
        return None
    return (maintenant_utc() - d).total_seconds() / 86400


def joueurs_voie_complement(deja):
    """Les meilleurs joueurs du classement jouent presque uniquement le Parcours des légendes : peu de combats de la voie des trophées.
    On ajoute donc des joueurs actifs de bons clans de France (membres avec assez de trophées, vus récemment)."""
    data = api_get(f"/locations/{LOCALISATION_FRANCE}/rankings/clans", {"limit": NB_CLANS_VOIE})
    clans = [it["tag"] for it in ((data or {}).get("items") or []) if it.get("tag")]

    def membres(tag):
        d = api_get(f"/clans/{enc(tag)}/members")
        return (d or {}).get("items") or []

    with ThreadPoolExecutor(max_workers=10) as ex:
        listes = list(ex.map(membres, clans))
    candidats = []
    for liste in listes:
        for m in liste:
            vu = _vu_depuis_jours(m.get("lastSeen", ""))
            if m.get("tag") and m["tag"] not in deja and m.get("trophies", 0) >= TROPHEES_MIN_VOIE and vu is not None and vu <= ACTIF_JOURS_VOIE:
                candidats.append(m["tag"])
    candidats = list(dict.fromkeys(candidats))      # un joueur une seule fois
    random.shuffle(candidats)                       # un échantillon différent à chaque passage : on couvre peu à peu tout le monde
    print(f"[voie] {len(candidats)} joueurs actifs trouvés dans {len(clans)} clans, {min(len(candidats), NB_JOUEURS_VOIE_PLUS)} ajoutés.", file=sys.stderr)
    return candidats[:NB_JOUEURS_VOIE_PLUS]


def joueurs_a_lire(mode):
    """Tags des joueurs dont on lit les combats, pour un mode."""
    base = _joueurs_a_lire_base(mode)
    if mode != "voie":
        return base
    try:
        return base + joueurs_voie_complement(set(base))
    except Exception as e:                          # le complément est un plus : en cas d'échec on garde le classement seul
        print(f"[voie] complément de joueurs indisponible : {e}", file=sys.stderr)
        return base


def _winrates_attendus(data):
    """(winrate lissé de chaque carte, winrate moyen du mode) d'après les données déjà enregistrées ; (_, None) si trop peu."""
    try:
        stats, p0, combats = stats_cartes(data)
    except Exception:
        return {}, None
    if combats < MIN_COMBATS_MODE:
        return {}, None
    return {i: s["wr"] for i, s in stats.items() if s["games"] >= MIN_PARTIES_CARTE}, p0


def collecter(mode, tags, data, paires=None):
    """Ajoute les nouveaux combats des joueurs (stats par carte). Renvoie leur nombre."""
    types = MODES[mode]["types"]

    def lire(tag):
        return tag, api_get(f"/players/{enc(tag)}/battlelog") or []

    with ThreadPoolExecutor(max_workers=10) as ex:
        logs = list(ex.map(lire, tags))
    nouveaux = 0
    attendus = None                         # winrate de chaque carte AVANT cette collecte (pour la force attendue des decks)
    trous = connus = 0
    for tag, combats in logs:
        derniere = data["last"].get(tag, "")
        plus_recent = derniere
        if derniere and combats:
            connus += 1
            if trou_possible(combats, derniere):
                trous += 1
        for b in combats:
            bt = b.get("battleTime", "")
            if not bt or bt <= derniere:
                continue
            plus_recent = max(plus_recent, bt)
            if b.get("type") not in types:
                continue
            eq = (b.get("team") or [None])[0]
            adv = (b.get("opponent") or [None])[0]
            if not eq or not adv:
                continue
            cartes = eq.get("cards") or []
            if len(cartes) != 8 or len({c["id"] for c in cartes}) != 8:
                continue
            c1, c2 = eq.get("crowns", 0), adv.get("crowns", 0)
            if c1 == c2:
                continue
            jour = f"{bt[:4]}-{bt[4:6]}-{bt[6:8]}"
            d = data["days"].setdefault(jour, {"b": 0, "w": 0, "c": {}})
            d["b"] += 1
            d["w"] += 1 if c1 > c2 else 0
            # diagnostic : combats et victoires par type de combat (pour comprendre les écarts de taux d'un jour à l'autre)
            t = d.setdefault("t", {}).setdefault(b.get("type", "?"), [0, 0])
            t[0] += 1
            t[1] += 1 if c1 > c2 else 0
            for c in cartes:
                e = d["c"].setdefault(str(c["id"]), [0, 0])
                e[0] += 1
                e[1] += 1 if c1 > c2 else 0
                data["cards"][str(c["id"])] = [c.get("name", "?"), c.get("elixirCost") or 0]
            if paires is not None:
                if attendus is None:
                    attendus = _winrates_attendus(data)
                wr_att, p0_att = attendus
                attendu = sum(wr_att.get(c["id"], p0_att) for c in cartes) / len(cartes) if p0_att is not None else None
                compter_paires(paires, jour, mode, sorted(c["id"] for c in cartes), c1 > c2,
                               {c["id"]: forme_carte(c) for c in cartes}, attendu)
                compter_duel(jour, mode, cartes, adv.get("cards") or [], c1 > c2)
                compter_formes(jour, mode, cartes, c1 > c2)
            nouveaux += 1
        if plus_recent:
            data["last"][tag] = plus_recent
    noter_trous(data, trous, connus)
    return nouveaux


TAILLE_JOURNAL = 25      # l'API ne rend que les 25 derniers combats d'un joueur
JOURS_SUIVI_TROUS = 30


def trou_possible(combats, derniere):
    """Vrai si le joueur a pu jouer plus de 25 combats depuis la collecte précédente : son journal est plein
    et même son plus ancien combat est plus récent que le dernier déjà enregistré (des combats ont pu être perdus)."""
    heures = [b.get("battleTime", "") for b in combats if b.get("battleTime")]
    return len(combats) >= TAILLE_JOURNAL and bool(heures) and min(heures) > derniere


def noter_trous(data, trous, connus, jour=None):
    """Garde par jour [joueurs avec un trou possible, joueurs comparables, collectes] (30 jours) pour juger
    s'il faut collecter plus souvent."""
    jour = jour or aujourdhui_utc().isoformat()
    suivi = data.setdefault("trous", {})
    e = suivi.setdefault(jour, [0, 0, 0])
    e[0] += trous
    e[1] += connus
    e[2] += 1
    for j in sorted(suivi)[:-JOURS_SUIVI_TROUS]:
        del suivi[j]
    data["_trous_collecte"] = (trous, connus)


_FORMES_DU_JOUR = {}     # jour -> mode -> id carte -> "n" / "e" / "h" -> [parties, victoires]
_CLES_CARTES = set()     # champs vus sur les cartes des combats (pour vérifier comment l'API note les héros)
FORME_MIN_PARTIES = 30   # il faut 30 parties dans une forme (et en forme normale) pour comparer
K_FORME = 100            # lissage : l'écart observé compte pour n / (n + 100)


def forme_carte(c):
    """'e' = jouée en évolution, 'h' = en héros, 'n' = normale (d'après les champs de la carte dans le combat)."""
    niveau = c.get("evolutionLevel") or 0
    if niveau == 2:
        return "h"        # l'API note evolutionLevel : 1 = évolution, 2 = héros (vérifié sur des combats réels)
    if niveau > 0:
        return "e"
    if any("hero" in k.lower() and not isinstance(v, (dict, list)) and v for k, v in c.items()):
        return "h"
    return "n"


def slot_carte(c):
    """Code « slots » du lien de copie de deck : 0 carte normale, 1 évolution, 2 héros (d'après evolutionLevel d'un combat)."""
    return {"e": 1, "h": 2}.get(forme_carte(c), 0)


def evolution_debloquee(c):
    """Profil : evolutionLevel 1 = évolution débloquée, 2 = héros, 3 = les deux."""
    return (c.get("evolutionLevel") or 0) in (1, 3)


def hero_debloque(c):
    return (c.get("evolutionLevel") or 0) in (2, 3)


def compter_formes(jour, mode, cartes, victoire):
    if mode not in ("classe", "voie"):
        return
    for c in cartes:
        if "id" not in c:
            continue
        _CLES_CARTES.update(c.keys())
        e = _FORMES_DU_JOUR.setdefault(jour, {}).setdefault(mode, {}).setdefault(str(c["id"]), {}).setdefault(forme_carte(c), [0, 0])
        e[0] += 1
        e[1] += 1 if victoire else 0


_DUELS_DU_JOUR = {}      # jour -> mode -> type de mon deck -> type du deck adverse -> [parties, victoires]


def archetype(cartes):
    """Type d'un deck = sa carte de victoire la plus chère (« Autre » s'il n'en a pas). cartes : [(nom, élixir)]."""
    victoires = [(e or 0, n) for n, e in cartes if n in CARTES_VICTOIRE]
    return max(victoires)[1] if victoires else "Autre"


def compter_duel(jour, mode, moi, adv, victoire):
    if mode not in ("classe", "voie"):
        return
    a = archetype([(c.get("name", "?"), c.get("elixirCost")) for c in moi])
    b = archetype([(c.get("name", "?"), c.get("elixirCost")) for c in adv])
    e = _DUELS_DU_JOUR.setdefault(jour, {}).setdefault(mode, {}).setdefault(a, {}).setdefault(b, [0, 0])
    e[0] += 1
    e[1] += 1 if victoire else 0


_DECKS_DU_JOUR = {}      # decks vus pendant cette collecte : jour -> mode -> "id,id,..." -> [parties, victoires]
_DECKS_FORMES_DU_JOUR = {}   # idem avec les formes : "id,idE,idH,..." (e = évolution, h = héros ; rien = normale)


def cle_deck_formes(ids, formes):
    """Clé d'un deck avec ses formes : cartes triées, suffixe e / h pour une évolution / un héros (ex. '26000000e,26000001')."""
    return ",".join(f"{i}{(formes or {}).get(i, 'n') if (formes or {}).get(i, 'n') != 'n' else ''}" for i in sorted(ids))


def lire_cle_deck_formes(cle):
    """Inverse de cle_deck_formes : renvoie (ids triés, {id: 'e'|'h'} pour les cartes non normales)."""
    ids, formes = [], {}
    for t in cle.split(","):
        if t and t[-1] in "eh":
            ids.append(int(t[:-1]))
            formes[int(t[:-1])] = t[-1]
        else:
            ids.append(int(t))
    return ids, formes


def charger_decks():
    try:
        with open(os.path.join(DOSSIER, FICHIER_DECKS), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("days", {})
    data.setdefault("duels", {})
    data.setdefault("formes", {})
    data.setdefault("decks_formes", {})
    return data


def sauver_decks():
    """Ajoute les decks vus pendant cette collecte au fichier, garde 10 jours et allège les vieux jours."""
    data = charger_decks()
    for jour, modes in _DECKS_DU_JOUR.items():
        for mode, decks in modes.items():
            cible = data["days"].setdefault(jour, {}).setdefault(mode, {})
            for cle, (g, w) in decks.items():
                e = cible.setdefault(cle, [0, 0])
                e[0] += g
                e[1] += w
    _DECKS_DU_JOUR.clear()
    for jour, modes in _DECKS_FORMES_DU_JOUR.items():
        for mode, decks in modes.items():
            cible = data["decks_formes"].setdefault(jour, {}).setdefault(mode, {})
            for cle, (g, w) in decks.items():
                e = cible.setdefault(cle, [0, 0])
                e[0] += g
                e[1] += w
    _DECKS_FORMES_DU_JOUR.clear()
    for jour, modes in _DUELS_DU_JOUR.items():
        for mode, mes in modes.items():
            for a, advs in mes.items():
                for b, (g, w) in advs.items():
                    e = data["duels"].setdefault(jour, {}).setdefault(mode, {}).setdefault(a, {}).setdefault(b, [0, 0])
                    e[0] += g
                    e[1] += w
    _DUELS_DU_JOUR.clear()
    for jour, modes in _FORMES_DU_JOUR.items():
        for mode, cartes in modes.items():
            for cid, formes in cartes.items():
                for f, (g, w) in formes.items():
                    e = data["formes"].setdefault(jour, {}).setdefault(mode, {}).setdefault(cid, {}).setdefault(f, [0, 0])
                    e[0] += g
                    e[1] += w
    _FORMES_DU_JOUR.clear()
    if _CLES_CARTES:
        print("Champs vus sur les cartes des combats : " + ", ".join(sorted(_CLES_CARTES)))
    aujourdhui = aujourdhui_utc()
    limite = (aujourdhui - datetime.timedelta(days=FENETRE_DECKS_JOURS)).strftime("%Y-%m-%d")
    allege = (aujourdhui - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    for jour in [j for j in data["days"] if j < limite]:
        del data["days"][jour]
    for jour in [j for j in data["duels"] if j < limite]:
        del data["duels"][jour]
    for jour in [j for j in data["formes"] if j < limite]:
        del data["formes"][jour]
    for jour in [j for j in data["decks_formes"] if j < limite]:
        del data["decks_formes"][jour]
    for jour, modes in data["decks_formes"].items():
        if jour < allege:
            for mode in modes:
                modes[mode] = {k: v for k, v in modes[mode].items() if v[0] >= 2}
    for jour, modes in data["days"].items():
        if jour < allege:
            for mode in modes:
                modes[mode] = {k: v for k, v in modes[mode].items() if v[0] >= 2}
    chemin = os.path.join(DOSSIER, FICHIER_DECKS)
    with open(chemin + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    os.replace(chemin + ".tmp", chemin)
    print(f"Decks enregistrés : {sum(len(m) for j in data['days'].values() for m in j.values())} decks sur {len(data['days'])} jours")


MIN_PARTIES_DUEL = 25            # un type de deck doit avoir 25 parties contre un adversaire pour qu'on en parle
MIN_PARTIES_TYPE_ADV = 100       # et le type adverse doit être assez répandu


def affrontements(arch, mode):
    """Résultats d'un type de deck contre les types adverses les plus joués : [(adversaire, winrate, parties)]."""
    total, miens = {}, {}
    for jour in charger_decks()["duels"].values():
        for a, advs in (jour.get(mode) or {}).items():
            for b, (g, w) in advs.items():
                total[b] = total.get(b, 0) + g
                if a == arch:
                    e = miens.setdefault(b, [0, 0])
                    e[0] += g
                    e[1] += w
    courants = sorted((b for b, g in total.items() if g >= MIN_PARTIES_TYPE_ADV and b != "Autre"), key=lambda b: -total[b])[:6]
    return [(b, miens[b][1] / miens[b][0], miens[b][0]) for b in courants if b in miens and miens[b][0] >= MIN_PARTIES_DUEL]


def _wilson(g, w, z=1.96):
    if g == 0:
        return 0.0
    p = w / g
    return (p + z * z / (2 * g) - z * math.sqrt((p * (1 - p) + z * z / (4 * g)) / g)) / (1 + z * z / g)


def _wilson_bornes(g, w, z=1.96):
    """Intervalle de confiance (≈95 %) d'un taux de victoire observé : (borne basse, borne haute)."""
    if g <= 0:
        return 0.0, 1.0
    p = w / g
    centre = p + z * z / (2 * g)
    marge = z * math.sqrt((p * (1 - p) + z * z / (4 * g)) / g)
    return (centre - marge) / (1 + z * z / g), (centre + marge) / (1 + z * z / g)


MIN_PARTIES_BIEN_MONTE = 15      # deck « bien monté » : un deck gagnant d'au moins 15 parties...
NIVEAUX_MANQUANTS_BIEN_MONTE = 1 # ...dont on ne garde que les cartes que tu as au niveau 15 ou 16 (le reste est remplacé)
MIN_PARTIES_MEILLEUR = 25        # pour proposer « le mieux classé » : au moins 25 parties
MAX_NIVEAUX_MEILLEUR = 2         # et seulement avec des cartes à 2 niveaux ou moins du max
ECART_MEILLEUR = 0.02            # et au moins 2 points de mieux que le deck proche


def deck_coherent(cartes, stats):
    """Un deck proposé doit tenir debout : assez de défense aérienne et un élixir moyen raisonnable."""
    da = defense_aerienne(cartes, stats)
    if da is not None and da < MIN_ANTI_AIR:
        return False
    couts = [stats[i]["elixir"] for i in cartes if i in stats and stats[i].get("elixir")]
    if len(couts) >= 7:
        moy = sum(couts) / len(couts)
        if moy < 2.4 or moy > 4.6:
            return False
    return True


def meilleur_deck_jouable(mode, profil, proche, evo_ids=frozenset(), stats=None):
    """Le deck le mieux classé chez les meilleurs joueurs que tu peux jouer avec tes niveaux (nécessite ton tag)."""
    if not profil:
        return None
    decks = {}
    for jour in charger_decks()["days"].values():
        for cle, (g, w) in (jour.get(mode) or {}).items():
            e = decks.setdefault(cle, [0, 0])
            e[0] += g
            e[1] += w
    meilleur = None
    for cle, (g, w) in decks.items():
        if g < MIN_PARTIES_MEILLEUR:
            continue
        cartes = [int(x) for x in cle.split(",")]
        if any(c not in profil or manque(profil[c]) > MAX_NIVEAUX_MEILLEUR for c in cartes):
            continue
        if stats and not deck_coherent(cartes, stats):
            continue
        perdues = [c for c in evo_ids if c not in cartes]
        sc = _wilson(g, w) - penalite_niveaux(cartes, profil) - EVO_PERTE * len(perdues)
        if meilleur is None or sc > meilleur["score"]:
            meilleur = {"cartes": cartes, "g": g, "w": w, "score": sc, "perdues": perdues}
    if not meilleur:
        return None
    if proche and meilleur["cartes"] == proche["cartes"]:
        return None
    if proche and meilleur["score"] < proche["score"] + ECART_MEILLEUR:
        return None
    return meilleur


def deck_bien_monte(mode, profil, stats, p0, evo_ids=frozenset()):
    """Un deck gagnant des meilleurs joueurs reconstruit avec des cartes que tu as au niveau 15-16 :
    les cartes pas assez montées sont remplacées par la meilleure carte du même rôle que tu as bien montée."""
    if not profil:
        return None
    decks = {}
    for jour in charger_decks()["days"].values():
        for cle, (g, w) in (jour.get(mode) or {}).items():
            e = decks.setdefault(cle, [0, 0])
            e[0] += g
            e[1] += w
    en_vue = sorted(((_wilson(g, w), cle, g, w) for cle, (g, w) in decks.items() if g >= MIN_PARTIES_BIEN_MONTE), reverse=True)[:40]
    pool = {i for i, c in profil.items() if manque(c) <= NIVEAUX_MANQUANTS_BIEN_MONTE and i in stats and stats[i]["games"] >= MIN_PARTIES_CARTE}
    meilleur = None
    for _, cle, g, w in en_vue:
        cartes = [int(x) for x in cle.split(",")]
        if any(c not in stats for c in cartes):
            continue
        nouveau, echanges = list(cartes), []
        a_remplacer = sorted((pos for pos, c in enumerate(cartes) if c not in pool),
                             key=lambda pos: -(manque(profil[cartes[pos]]) if cartes[pos] in profil else 9))   # la plus en retard d'abord
        for pos in a_remplacer:
            c = cartes[pos]
            candidats = [e for e in pool if e not in nouveau and penalite_remplacement(e, c, stats, cartes) is not None]
            if not candidats:
                nouveau = None
                break
            e = max(candidats, key=lambda x: note_deck(nouveau[:pos] + [x] + nouveau[pos + 1:], stats, p0, profil)
                    - penalite_remplacement(x, c, stats, cartes))
            echanges.append((c, e))
            nouveau[pos] = e
        if nouveau is None or not coherent_apres_changement(cartes, nouveau, stats):
            continue
        perdues = [c for c in evo_ids if c not in nouveau]
        note = note_deck(nouveau, stats, p0, profil) - EVO_PERTE * len(perdues)
        if meilleur is None or note > meilleur["note"]:
            meilleur = {"cartes": nouveau, "echanges": echanges, "note": note, "g": g, "w": w, "perdues": perdues}
    return meilleur


def deck_proche(ids, mode, profil, evo_ids=frozenset()):
    """Le deck des meilleurs joueurs le plus proche du tien (au moins 5 cartes communes), que tu peux jouer avec tes niveaux.
    Renvoie (deck, tes_stats) ; deck = {cartes, g, w, communes, manquantes} ou None."""
    decks = {}
    for jour in charger_decks()["days"].values():
        for cle, (g, w) in (jour.get(mode) or {}).items():
            e = decks.setdefault(cle, [0, 0])
            e[0] += g
            e[1] += w
    moi = set(ids)
    cle_moi = ",".join(str(i) for i in sorted(ids))
    candidats = []
    for cle, (g, w) in decks.items():
        if g < MIN_PARTIES_DECK or cle == cle_moi:
            continue
        cartes = [int(x) for x in cle.split(",")]
        communes = len(moi & set(cartes))
        if communes < MIN_CARTES_COMMUNES:
            continue
        manquantes = [c for c in cartes if profil and (c not in profil or manque(profil[c]) > MAX_NIVEAUX_MANQUANTS)]
        perdues = [c for c in evo_ids if c not in cartes]
        candidats.append({"cartes": cartes, "g": g, "w": w, "communes": communes, "manquantes": manquantes,
                          "perdues": perdues,
                          "score": _wilson(g, w) - penalite_niveaux(cartes, profil) - EVO_PERTE * len(perdues)})
    if not candidats:
        return None, decks.get(cle_moi)
    jouables = [c for c in candidats if not c["manquantes"]]
    if not jouables:                    # à défaut, un deck dont il manque au plus 2 cartes que tu possèdes (à monter), jamais un deck impossible
        jouables = [c for c in candidats if len(c["manquantes"]) <= 2 and all(m in (profil or {}) for m in c["manquantes"])]
    if not jouables:
        return None, decks.get(cle_moi)
    return max(jouables, key=lambda c: (c["score"], c["communes"])), decks.get(cle_moi)


def variante(i, formes):
    """'26000000:e' : une carte et sa forme (n = normale, e = évolution, h = héros)."""
    return f"{i}:{(formes or {}).get(i, 'n')}"


def cle_paire_formes(a, b, formes):
    """Clé d'une paire avec les formes : cartes triées par identifiant (ex. '26000000:h-26000001:e')."""
    a, b = min(a, b), max(a, b)
    return f"{variante(a, formes)}-{variante(b, formes)}"


def compter_paires(paires, jour, mode, ids, victoire, formes=None, attendu=None):
    """Ajoute un combat aux compteurs : cartes seules et 28 paires de cartes du deck.
    Avec `formes` ({id: 'n'|'e'|'h'}), compte aussi les variantes non normales (« cf ») et les paires qui en contiennent (« pf »).
    Avec `attendu` (winrate attendu du deck d'après ses 8 cartes), chaque paire garde aussi la somme de ces attendus :
    la synergie pourra alors être mesurée « en plus de la force du deck » (une paire ne paraît plus bonne juste parce que
    les 6 autres cartes de son deck sont bonnes)."""
    m = paires["days"].setdefault(jour, {}).setdefault(mode, {"b": 0, "w": 0, "c": {}, "p": {}})
    v = 1 if victoire else 0
    if attendu is not None:
        m["be"] = m.get("be", 0) + 1
    if mode in ("classe", "voie"):
        e = _DECKS_DU_JOUR.setdefault(jour, {}).setdefault(mode, {}).setdefault(",".join(str(i) for i in sorted(ids)), [0, 0])
        e[0] += 1
        e[1] += v
        if formes is not None:
            e = _DECKS_FORMES_DU_JOUR.setdefault(jour, {}).setdefault(mode, {}).setdefault(cle_deck_formes(ids, formes), [0, 0])
            e[0] += 1
            e[1] += v
    m["b"] += 1
    m["w"] += v
    for i, a in enumerate(ids):
        e = m["c"].setdefault(str(a), [0, 0])
        e[0] += 1
        e[1] += v
        for b in ids[i + 1:]:
            e = m["p"].setdefault(f"{a}-{b}", [0, 0])
            e[0] += 1
            e[1] += v
            if attendu is not None:
                if len(e) == 2:
                    e += [0, 0.0]                   # [parties, victoires, parties avec attendu, somme des attendus]
                e[2] += 1
                e[3] = round(e[3] + attendu, 4)
            if formes is not None and (formes.get(a, "n") != "n" or formes.get(b, "n") != "n"):
                e = m.setdefault("pf", {}).setdefault(cle_paire_formes(a, b, formes), [0, 0])
                e[0] += 1
                e[1] += v
    if formes is not None:
        for a in ids:
            if formes.get(a, "n") != "n":
                e = m.setdefault("cf", {}).setdefault(variante(a, formes), [0, 0])
                e[0] += 1
                e[1] += v


def charger_paires(strict=False):
    chemin = os.path.join(DOSSIER, FICHIER_PAIRES)
    vide = {"version": 1, "days": {}}
    if not os.path.exists(chemin):
        return vide
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        print(f"[ERREUR] Fichier illisible ({chemin}) : {e}", file=sys.stderr)
        if strict:
            sys.exit(1)
        return vide
    data.setdefault("days", {})
    return data


def sauver_paires(data):
    chemin = os.path.join(DOSSIER, FICHIER_PAIRES)
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    os.replace(tmp, chemin)


def nettoyer_paires(paires, aujourdhui):
    """Supprime les jours trop anciens ; les paires vues une seule fois dans un jour déjà ancien sont allégées."""
    limite = (aujourdhui - datetime.timedelta(days=FENETRE_PAIRES_JOURS)).strftime("%Y-%m-%d")
    allege = (aujourdhui - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    for jour in [j for j in paires["days"] if j < limite]:
        del paires["days"][jour]
    for jour, modes in paires["days"].items():
        if jour >= allege:
            continue
        for m in modes.values():
            m["p"] = {k: v for k, v in m["p"].items() if v[0] >= 2}
            if "pf" in m:
                m["pf"] = {k: v for k, v in m["pf"].items() if v[0] >= 2}


def _bases_jours(paires, modes):
    """Taux de victoire de chaque (jour, mode) et taux global de la sélection.
    Le taux moyen des combats varie beaucoup d'un jour à l'autre dans la collecte (en guerre : 5 à 80 % selon le jour,
    constaté le 16/12/2026). Une carte ou une paire surtout jouée les « bons » jours paraissait meilleure qu'elle n'est :
    toutes les victoires sont donc recentrées sur la moyenne de leur jour avant les calculs (voir _recentre)."""
    b = w = 0
    bases = {}
    for jour, j in paires["days"].items():
        for nom, m in j.items():
            if nom not in modes or not m.get("b"):
                continue
            b += m["b"]
            w += m["w"]
            bases[(jour, nom)] = m["w"] / m["b"]
    return bases, (w / b if b else 0.5), b, w


def _recentre(v, g, p_jour, p_global):
    """Victoires « à jours égaux » : on retire l'avantage (ou le handicap) du jour où les parties ont été jouées."""
    return v - g * p_jour + g * p_global


def _somme(paires, modes):
    """Additionne les jours de la fenêtre. Renvoie (combats, victoires, cartes, paires).
    Les victoires des cartes et des paires sont recentrées sur la moyenne de leur jour (_bases_jours)."""
    bases, pg, b, w = _bases_jours(paires, modes)
    cartes, duos = {}, {}
    for jour, j in paires["days"].items():
        for nom, m in j.items():
            if nom not in modes or not m.get("b"):
                continue
            pj = bases[(jour, nom)]
            for k, (g, v) in m["c"].items():
                e = cartes.setdefault(k, [0, 0])
                e[0] += g
                e[1] += _recentre(v, g, pj, pg)
            for k, x in m["p"].items():
                e = duos.setdefault(k, [0, 0])
                e[0] += x[0]
                e[1] += _recentre(x[1], x[0], pj, pg)
    return b, w, cartes, duos


def _lifts(b, w, cartes, duos, minimum):
    """Écart brut de chaque paire : winrate réel de la paire moins ce que laissent attendre ses deux cartes."""
    if b == 0:
        return {}
    p0 = w / b
    res = {}
    for k, (g, v) in duos.items():
        if g < minimum:
            continue
        a, c = k.split("-")
        ca, cc = cartes.get(a), cartes.get(c)
        if not ca or not cc or ca[0] == 0 or cc[0] == 0:
            continue
        # winrate de chaque carte hors parties jouées avec l'autre (sinon la synergie se cache dans la moyenne)
        ga, gc = ca[0] - g, cc[0] - g
        if ga < 30 or gc < 30:
            continue
        attendu = (ca[1] - v) / ga + (cc[1] - v) / gc - p0
        res[k] = (g, v / g - attendu)
    return res


def _somme_formes(paires, modes):
    """Additionne les variantes de cartes (« cf ») et les paires avec formes (« pf ») sur la fenêtre (victoires à jours égaux)."""
    bases, pg, _, _ = _bases_jours(paires, modes)
    cf, pf = {}, {}
    for jour, j in paires["days"].items():
        for nom, m in j.items():
            if nom not in modes or not m.get("b"):
                continue
            pj = bases[(jour, nom)]
            for src, dst in ((m.get("cf") or {}, cf), (m.get("pf") or {}, pf)):
                for k, (g, v) in src.items():
                    e = dst.setdefault(k, [0, 0])
                    e[0] += g
                    e[1] += _recentre(v, g, pj, pg)
    return cf, pf


def _lifts_formes(b, w, cartes, cf, pf, minimum):
    """Comme _lifts, mais pour des variantes de cartes : écart de la paire (ex. Chevalier héros + Mega Chevalier évo)
    par rapport à ce qu'on attend de chaque variante jouée hors de cette paire. Une carte normale = ses parties moins ses variantes."""
    if b == 0:
        return {}
    p0 = w / b

    def variante_stats(i, f):
        if f != "n":
            return cf.get(f"{i}:{f}")
        tot = cartes.get(str(i))
        if not tot:
            return None
        g, v = tot
        for ff in ("e", "h"):
            x = cf.get(f"{i}:{ff}")
            if x:
                g -= x[0]
                v -= x[1]
        return [g, v]

    res = {}
    for k, (g, v) in pf.items():
        if g < minimum:
            continue
        (a, fa), (c, fc) = (t.split(":") for t in k.split("-"))
        sa, sc = variante_stats(a, fa), variante_stats(c, fc)
        if not sa or not sc:
            continue
        ga, gc = sa[0] - g, sc[0] - g
        if ga < MIN_PARTIES_HORS_PAIRE_FORME or gc < MIN_PARTIES_HORS_PAIRE_FORME:
            continue
        attendu = (sa[1] - v) / ga + (sc[1] - v) / gc - p0
        res[k] = (g, v / g - attendu)
    return res


def calculer_synergies_formes(paires, glob, modes_base, lissage=LISSAGE_SYNERGIE):
    """Synergie de chaque paire AVEC formes. Chaque valeur est rapprochée de la synergie de la paire sans forme
    (celle du mode, sinon la globale) quand elle a peu de parties : sans assez de données, on retombe sur l'ancien calcul."""
    tous = set(MODES)
    b, w, cartes, _ = _somme(paires, tous)
    cf, pf = _somme_formes(paires, tous)

    def base(k):
        a, c = (t.split(":")[0] for t in k.split("-"))
        return f"{a}-{c}"

    gl = {}
    for k, (g, brut) in _lifts_formes(b, w, cartes, cf, pf, MIN_PARTIES_PAIRE_FORME).items():
        ref = glob.get(base(k), 0.0)
        gl[k] = round((brut * g + lissage * ref) / (g + lissage), 4)
    par_mode = {}
    for nom in MODES:
        bm, wm, cm, _ = _somme(paires, {nom})
        cfm, pfm = _somme_formes(paires, {nom})
        res = {}
        for k, (g, brut) in _lifts_formes(bm, wm, cm, cfm, pfm, MIN_PARTIES_PAIRE_FORME_MODE).items():
            ref = modes_base.get(nom, {}).get(base(k), glob.get(base(k), 0.0))
            res[k] = round((brut * g + lissage * ref) / (g + lissage), 4)
        par_mode[nom] = res
    return {"global": gl, "modes": par_mode}


def _somme_deck(paires, modes):
    """Comme _somme, mais seulement les combats enregistrés avec la force attendue du deck.
    Renvoie (combats, {carte: [g, v, somme_attendus]}, {paire: [g, v, somme_attendus]}).
    Les totaux d'une carte se déduisent de ses 7 paires dans chaque combat (somme des paires / 7)."""
    b = 0
    duos = {}
    bases, pg, _, _ = _bases_jours(paires, modes)
    for jour, j in paires["days"].items():
        for nom, m in j.items():
            if nom not in modes or not m.get("b"):
                continue
            b += m.get("be", 0)
            pj = bases[(jour, nom)]
            for k, x in m["p"].items():
                if len(x) < 4 or not x[2]:
                    continue
                e = duos.setdefault(k, [0, 0, 0.0])
                # seules les parties avec attendu comptent ; leurs victoires sont estimées au prorata (les deux séries sont mêlées
                # seulement le jour où la nouvelle collecte a commencé), puis ramenées à jours égaux
                e[0] += x[2]
                e[1] += _recentre(x[1] * x[2] / x[0], x[2], pj, pg)
                e[2] += x[3]
    cartes = {}
    for k, (g, v, att) in duos.items():
        for c in k.split("-"):
            e = cartes.setdefault(c, [0.0, 0.0, 0.0])
            e[0] += g / 7
            e[1] += v / 7
            e[2] += att / 7
    return b, cartes, duos


def _lifts_deck(cartes, duos, minimum):
    """Écart brut de chaque paire « en plus de la force de son deck » : (victoires − attendu) moyen avec la paire,
    moins celui de chaque carte jouée sans l'autre."""
    res = {}
    for k, (g, v, att) in duos.items():
        if g < minimum:
            continue
        a, c = k.split("-")
        ca, cc = cartes.get(a), cartes.get(c)
        if not ca or not cc:
            continue
        ga, gc = ca[0] - g, cc[0] - g
        if ga < 30 or gc < 30:
            continue
        r_paire = (v - att) / g
        r_a = (ca[1] - v - (ca[2] - att)) / ga
        r_c = (cc[1] - v - (cc[2] - att)) / gc
        res[k] = (g, r_paire - (r_a + r_c) / 2)
    return res


def lissage_mesure(paires, methode):
    """Lissage qui prédit le mieux : on calcule les écarts bruts sur les jours pairs, on les lisse avec chaque valeur testée,
    et on garde celle qui prédit le mieux les écarts des jours impairs (et inversement). Plus les données sont bruitées,
    plus le lissage retenu est fort. Renvoie LISSAGE_SYNERGIE s'il n'y a pas assez de données."""
    jours = sorted(paires["days"])
    if len(jours) < 6:
        return LISSAGE_SYNERGIE
    erreurs = {k: 0.0 for k in LISSAGES_TESTES}
    n = 0
    for app, test in ((jours[0::2], jours[1::2]), (jours[1::2], jours[0::2])):
        A, B = ({"days": {j: paires["days"][j] for j in sel}} for sel in (app, test))
        la, lb = (_lifts_globaux(x, methode, MIN_PARTIES_PAIRE // 2) for x in (A, B))
        communs = [k for k in la if k in lb]
        n += len(communs)
        for lis in LISSAGES_TESTES:
            erreurs[lis] += sum((la[k][1] * la[k][0] / (la[k][0] + lis) - lb[k][1]) ** 2 for k in communs)
    if n < 200:
        return LISSAGE_SYNERGIE
    return min(LISSAGES_TESTES, key=lambda k: erreurs[k])


def _lifts_globaux(paires, methode, minimum, modes=None):
    modes = modes or set(MODES)
    if methode == "deck":
        _, cartes, duos = _somme_deck(paires, modes)
        return _lifts_deck(cartes, duos, minimum)
    b, w, cartes, duos = _somme(paires, modes)
    return _lifts(b, w, cartes, duos, minimum)


def _citable(g, brut, lisse, p=0.55):
    """La paire peut être citée : écart lissé d'au moins 1 point, et écart brut au-delà du hasard (Z_CITATION erreurs-types)."""
    return abs(lisse) >= SEUIL_CITATION and abs(brut) / math.sqrt(p * (1 - p) / g) >= Z_CITATION


def calculer_synergies(paires):
    """Synergie de chaque paire fréquente : globale (tous modes) et propre à chaque mode.
    - Méthode « deck » (dès que COMBATS_METHODE_DECK combats ont leur force attendue) : écart de la paire en plus de la force
      de son deck ; sinon méthode « cartes » (ancienne) : écart par rapport à ce que laissent attendre ses deux cartes.
    - Le lissage est mesuré sur les données (lissage_mesure) au lieu d'être fixé à la main.
    - « citables » : paires assez fiables pour être citées dans les messages."""
    tous = set(MODES)
    be, _, _ = _somme_deck(paires, tous)
    methode = "deck" if be >= COMBATS_METHODE_DECK else "cartes"
    lissage = lissage_mesure(paires, methode)
    b, _, _, _ = _somme(paires, tous)
    glob, citables = {}, {"global": [], "modes": {}}
    for k, (g, brut) in _lifts_globaux(paires, methode, MIN_PARTIES_PAIRE).items():
        glob[k] = brut * g / (g + lissage)
        if _citable(g, brut, glob[k]):
            citables["global"].append(k)
    modes = {}
    for nom in MODES:
        res, cit = {}, []
        for k, (g, brut) in _lifts_globaux(paires, methode, MIN_PARTIES_PAIRE_MODE, {nom}).items():
            ref = glob.get(k, 0.0)
            res[k] = round((brut * g + lissage * ref) / (g + lissage), 4)
            if _citable(g, brut, res[k]):
                cit.append(k)
        modes[nom] = res
        citables["modes"][nom] = sorted(cit)
    citables["global"].sort()
    glob = {k: round(v, 4) for k, v in glob.items()}
    return {"version": 3, "ts": maintenant_utc().isoformat(), "fenetre_jours": FENETRE_PAIRES_JOURS,
            "combats": b, "methode": methode, "combats_methode_deck": be, "lissage": lissage,
            "global": glob, "modes": modes, "citables": citables,
            "formes": calculer_synergies_formes(paires, glob, modes, lissage)}


def commande_synergies():
    paires = charger_paires(strict=True)
    syn = calculer_synergies(paires)
    chemin = os.path.join(DOSSIER, FICHIER_SYNERGIES)
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(syn, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    os.replace(tmp, chemin)
    print(f"Synergies : méthode « {syn['methode']} » ({syn['combats_methode_deck']} combats avec force du deck, "
          f"il en faut {COMBATS_METHODE_DECK}), lissage mesuré {syn['lissage']}, "
          f"paires citables : {len(syn['citables']['global'])} globales")
    print(f"Synergies : {syn['combats']} combats, {len(syn['global'])} paires globales, "
          + ", ".join(f"{m} {len(v)}" for m, v in syn["modes"].items())
          + f" · paires avec formes : {len(syn['formes']['global'])} globales, "
          + ", ".join(f"{m} {len(v)}" for m, v in syn["formes"]["modes"].items()))


_SYN = {"data": None, "mode": None}


def charger_synergies():
    chemin = os.path.join(DOSSIER, FICHIER_SYNERGIES)
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def definir_synergies(mode):
    _SYN["data"], _SYN["mode"] = charger_synergies(), mode


def synergie_paire(a, b, syn, mode, formes=None):
    """Synergie de la paire. Avec `formes` ({id: 'n'|'e'|'h'}) et une carte non normale, on prend d'abord la valeur de la paire
    avec ces formes (mode, puis globale) ; sans donnée sur cette variante, on retombe sur la paire sans forme."""
    if not syn:
        return 0.0
    if formes and (formes.get(a, "n") != "n" or formes.get(b, "n") != "n"):
        kf = cle_paire_formes(a, b, formes)
        sf = syn.get("formes") or {}
        v = (sf.get("modes") or {}).get(mode, {}).get(kf)
        if v is None:
            v = (sf.get("global") or {}).get(kf)
        if v is not None:
            return v
    k = f"{min(a, b)}-{max(a, b)}"
    v = (syn.get("modes") or {}).get(mode, {}).get(k)
    return v if v is not None else (syn.get("global") or {}).get(k, 0.0)


def bonus_synergie(ids, syn, mode, formes=None):
    """Effet des paires sur le winrate estimé du deck (même échelle qu'une moyenne de 8 cartes)."""
    if not syn:
        return 0.0
    ids = list(ids)
    total = sum(max(-PLAFOND_PAIRE, min(PLAFOND_PAIRE, synergie_paire(ids[i], ids[j], syn, mode, formes)))
                for i in range(len(ids)) for j in range(i + 1, len(ids)))
    return max(-PLAFOND_BONUS, min(PLAFOND_BONUS, POIDS_SYNERGIE * total / len(ids)))


ETIQUETTE_FORME = {"e": " (Evo)", "h": " (Héros)"}


def lignes_synergie(ids, syn, mode, nom, formes=None):
    """Meilleure et pire paire du deck, si elles pèsent assez. Avec `formes`, la forme jouée (Evo / Héros) est précisée."""
    if not syn:
        return []
    f = formes or {}

    def libelle(i):
        return nom(i) + ETIQUETTE_FORME.get(f.get(i, "n"), "")

    cit = syn.get("citables")
    if cit is not None:                      # fichier récent : seules les paires assez fiables peuvent être citées
        permises = set(cit.get("modes", {}).get(mode, [])) | set(cit.get("global", []))
    paires = sorted(((synergie_paire(ids[i], ids[j], syn, mode, f), ids[i], ids[j])
                     for i in range(len(ids)) for j in range(i + 1, len(ids))
                     if cit is None or f"{min(ids[i], ids[j])}-{max(ids[i], ids[j])}" in permises), key=lambda x: x[0])
    res = []
    if paires and paires[-1][0] >= SEUIL_CITATION:
        v, a, b = paires[-1]
        res.append(f"✨ Bonne synergie : {libelle(a)} + {libelle(b)} (écart observé chez les meilleurs pour cette paire : `{100 * min(v, PLAFOND_PAIRE):+.1f}` pt ; son effet direct sur la note du deck est bien plus petit)")
    if paires and paires[0][0] <= -SEUIL_CITATION:
        v, a, b = paires[0]
        res.append(f"⚠️ Paire qui sous-performe : {libelle(a)} + {libelle(b)} (écart observé chez les meilleurs pour cette paire : `{100 * max(v, -PLAFOND_PAIRE):+.1f}` pt ; son effet direct sur la note du deck est bien plus petit)")
    return res


def nettoyer(data, mode, aujourdhui):
    limite = (aujourdhui - datetime.timedelta(days=MODES[mode]["jours"])).strftime("%Y-%m-%d")
    for jour in [j for j in data["days"] if j < limite]:
        del data["days"][jour]


def aujourdhui_utc():
    return maintenant_utc().date()


def collecte_tous_modes():
    manquants = [] if API_KEY else ["CR_API_KEY"]
    if manquants:
        print(f"[ERREUR] Variable(s) manquante(s) : {', '.join(manquants)}", file=sys.stderr)
        sys.exit(1)
    jour_semaine = aujourdhui_utc().weekday()
    paires = charger_paires(strict=True)
    echecs = 0
    for mode in MODES:
        if mode == "gdc" and jour_semaine not in (0, 3, 4, 5, 6):   # la guerre va du jeudi au lundi
            print("gdc : hors période de guerre, rien à collecter")
            continue
        tags = joueurs_a_lire(mode)
        if not tags:
            print(f"[ERREUR] {mode} : classement introuvable.", file=sys.stderr)
            echecs += 1
            continue
        data = charger_donnees(mode, strict=True)
        n = collecter(mode, tags, data, paires)
        nettoyer(data, mode, aujourdhui_utc())
        trous, connus = data.pop("_trous_collecte", (0, 0))
        sauver_donnees(mode, data)
        print(f"{mode} : {len(tags)} joueurs lus, {n} nouveaux combats ({len(data['days'])} jours en mémoire)")
        if connus:
            print(f"{mode} : {trous} joueur(s) sur {connus} ont pu dépasser 25 combats depuis la collecte précédente "
                  f"({trous / connus * 100:.1f} %) : des combats ont pu être perdus")
    nettoyer_paires(paires, aujourdhui_utc())
    sauver_paires(paires)
    sauver_decks()
    if echecs == len(MODES):
        sys.exit(1)


# ========================
# 🔹 Évaluation d'un deck
# ========================
def stats_cartes(data):
    """Winrate lissé et usage de chaque carte. Renvoie (par_carte, p0, nb_combats)."""
    jeux, vict, combats = {}, {}, 0
    tot_b = sum(j["b"] for j in data["days"].values())
    pg = sum(j["w"] for j in data["days"].values()) / tot_b if tot_b else 0.5
    for j in data["days"].values():
        combats += j["b"]
        pj = j["w"] / j["b"] if j["b"] else pg
        for cid, (g, w) in j["c"].items():
            jeux[int(cid)] = jeux.get(int(cid), 0) + g
            vict[int(cid)] = vict.get(int(cid), 0) + _recentre(w, g, pj, pg)      # à jours égaux (voir _bases_jours)
    total_g = sum(jeux.values())
    p0 = sum(vict.values()) / total_g if total_g else 0.5
    par_carte = {}
    for cid, g in jeux.items():
        nom, elixir = data["cards"].get(str(cid), ["?", 0])
        par_carte[cid] = {"name": nom, "elixir": elixir, "games": g,
                          "wr": (vict[cid] + LISSAGE * p0) / (g + LISSAGE),
                          "usage": g / combats if combats else 0}
    return par_carte, p0, combats


# Sous-rôles : une troupe n'en remplace une autre que si elle joue le même rôle (un tank léger ne remplace pas une nuée,
# un sort léger ne remplace pas un gros sort). Une carte absente de ces listes retombe sur le rôle général.
SOUS_ROLES = {}
for _g, _noms in {
    "distance": ["Musketeer", "Archers", "Wizard", "Witch", "Princess", "Dart Goblin", "Hunter", "Firecracker", "Magic Archer",
                 "Electro Wizard", "Ice Wizard", "Executioner", "Bowler", "Night Witch", "Mother Witch", "Fisherman", "Cannon Cart",
                 "Archer Queen", "Zappies", "Rascals"],
    "volant": ["Minions", "Minion Horde", "Baby Dragon", "Mega Minion", "Inferno Dragon", "Electro Dragon", "Flying Machine",
               "Phoenix", "Skeleton Dragons", "Bats"],
    "melee": ["Knight", "Valkyrie", "Mini P.E.K.K.A", "Dark Prince", "Prince", "Ice Golem", "Lumberjack", "Bandit", "Royal Ghost",
              "Golden Knight", "Skeleton King", "Monk", "Mighty Miner", "Berserker", "Boss Bandit", "Elite Barbarians",
              "Giant Skeleton", "Battle Healer", "Guards"],
    "nuee": ["Skeleton Army", "Goblin Gang", "Goblins", "Spear Goblins", "Barbarians", "Royal Recruits", "Skeletons"],
    "petit": ["Ice Spirit", "Fire Spirit", "Electro Spirit", "Heal Spirit", "Bomber", "Wall Breakers"],
    "sort_leger": ["Zap", "Arrows", "The Log", "Giant Snowball", "Barbarian Barrel", "Goblin Curse", "Royal Delivery"],
    "sort_degats": ["Fireball", "Poison", "Lightning", "Rocket", "Earthquake", "Void"],
    "sort_utile": ["Rage", "Clone", "Mirror", "Tornado", "Freeze", "Vines"],
}.items():
    for _n in _noms:
        SOUS_ROLES[_n] = _g
FAMILLES_ROLES = [{"distance", "volant"}, {"melee"}, {"nuee", "petit"}]


def role(nom):
    if nom in CARTES_VICTOIRE:
        return "victoire"
    if nom in SORTS:
        return "sort"
    if nom in BATIMENTS:
        return "batiment"
    return "troupe"


def roles_compatibles(nom_a, nom_b):
    """Peut-on remplacer une carte par l'autre ? Même rôle général, et même famille quand on la connaît."""
    if role(nom_a) != role(nom_b):
        return False
    sa, sb = SOUS_ROLES.get(nom_a), SOUS_ROLES.get(nom_b)
    if sa is None or sb is None or sa == sb:
        return True
    return any(sa in f and sb in f for f in FAMILLES_ROLES)


PENALITE_FAMILLE = 0.002        # remplacer une carte par une autre famille du même rôle (ex. mêlée -> nuée) coûte ce malus
PENALITE_ELIXIR_1 = 0.001       # un point d'élixir de plus que l'écart toléré
PENALITE_ELIXIR_2 = 0.003       # deux points de plus ; au-delà, interdit


# Cartes qui servent à défendre contre les airs : à dégâts de zone (nuées, Ballon accompagné) ou à dégâts ciblés (gros air seul)
ZONE_AIR = {"Arrows", "Fireball", "Lightning", "Poison", "Baby Dragon", "Wizard", "Witch", "Mother Witch", "Executioner",
            "Minion Horde", "Electro Dragon", "Bats", "Skeleton Dragons", "Void"}
CIBLE_AIR = {"Inferno Tower", "Inferno Dragon", "Tesla", "Musketeer", "Hunter", "Mega Minion", "Archers", "Firecracker", "Magic Archer",
             "Electro Wizard", "Dart Goblin", "Three Musketeers", "Archer Queen", "Little Prince", "Phoenix", "Zappies", "Princess"}
PENALITE_ROLE = 0.003           # changer de rôle général quand c'est permis (troupe <-> bâtiment, ou carte qui comble une faiblesse)
CORRIGE = {"air_zone": ZONE_AIR, "air_cible": CIBLE_AIR}
# défense aérienne fragile / unique : une carte solide (qui ne meurt pas à un petit sort) peut aussi la renforcer, même d'un autre rôle (FRAGILES_PETIT_SORT est défini plus bas, d'où le calcul à la demande)
_CORRIGE_AIR_SOLIDE = None        # faiblesses qu'une carte d'un autre rôle peut combler


def role_croise_permis(entrant, sortant, stats, ids):
    """Un changement de rôle général n'est permis que dans deux cas : une troupe et un bâtiment (deux façons de défendre au sol),
    ou une carte qui comble une faiblesse précise du deck (par exemple une réponse aux airs qui manque). Jamais une carte de victoire,
    et jamais un sort contre une troupe sans faiblesse à corriger."""
    a, b = stats[entrant]["name"], stats[sortant]["name"]
    ra, rb = role(a), role(b)
    if "victoire" in (ra, rb):
        return False
    if {ra, rb} == {"troupe", "batiment"}:
        return True
    if ids is None:
        return False
    faiblesses = problemes_structure(ids, stats)
    if ({"air_fragile", "air_peu"} & faiblesses) and a in ANTI_AIR and a not in FRAGILES_PETIT_SORT:
        return True                     # défense aérienne fragile : une carte solide qui touche les airs peut la renforcer
    return any(k in faiblesses and a in CORRIGE[k] for k in CORRIGE)


def penalite_remplacement(entrant, sortant, stats, ids=None):
    """Coût (en winrate) d'un remplacement, ou None s'il est interdit.
    Un changement de rôle général (carte de victoire, sort, bâtiment, troupe) est interdit, sauf troupe <-> bâtiment ou carte qui comble
    une faiblesse du deck (quand `ids`, le deck actuel, est donné) : il coûte alors PENALITE_ROLE. Plus de 2 points d'élixir au-delà de
    l'écart toléré (1 point d'écart, 2 entre sorts) est interdit. Le reste est permis avec un malus : une autre famille du même rôle,
    un écart d'élixir un peu plus grand."""
    if entrant not in stats or sortant not in stats:
        return None
    a, b = stats[entrant], stats[sortant]
    pen = 0.0
    if role(a["name"]) != role(b["name"]):
        if not role_croise_permis(entrant, sortant, stats, ids):
            return None
        pen = PENALITE_ROLE
    elif not roles_compatibles(a["name"], b["name"]):
        pen = PENALITE_FAMILLE
    tolerance = 2 if "sort" in (role(a["name"]), role(b["name"])) else 1
    exces = abs((a["elixir"] or 0) - (b["elixir"] or 0)) - tolerance
    if exces >= 3:
        return None
    if exces == 2:
        pen += PENALITE_ELIXIR_2
    elif exces == 1:
        pen += PENALITE_ELIXIR_1
    return pen


def remplacement_possible(entrant, sortant, stats):
    """Remplacement sans aucun malus (même famille, écart d'élixir toléré)."""
    return penalite_remplacement(entrant, sortant, stats) == 0.0


def penalite_niveaux(ids, profil):
    """Perte moyenne estimée (par carte) due aux niveaux manquants ; une carte absente du profil compte comme très en retard."""
    if not profil:
        return 0.0
    total = 0.0
    for i in ids:
        m = niveaux_manquants(i, profil)
        total += PENALITE_NIVEAU * m + PENALITE_NIVEAU_EXTRA * max(0, m - 4)
    return total / len(ids)


def niveau_jeu(carte):
    return carte.get("level", 0) + 16 - carte.get("maxLevel", 16)


def manque(carte):
    return max(0, carte.get("maxLevel", carte.get("level", 0)) - carte.get("level", 0))


NIVEAUX_CARTE_ABSENTE = 6    # une carte absente du profil est une carte que tu n'as pas : comptée comme 6 niveaux de retard


def niveaux_manquants(i, profil):
    """Niveaux qui manquent à la carte i ; 0 si on ne connaît pas le profil, NIVEAUX_CARTE_ABSENTE si tu ne la possèdes pas."""
    if not profil:
        return 0
    return manque(profil[i]) if i in profil else NIVEAUX_CARTE_ABSENTE


def winrate_retenu(ids, score, deck, stats, p0, profil):
    """Winrate affiché : l'estimation à partir des cartes, mêlée au VRAI winrate du deck exact quand il a assez de parties chez les
    meilleurs (plus il a de parties, plus le réel compte). Le réel est corrigé de tes niveaux (les meilleurs ont leurs cartes au max).
    Renvoie (winrate, parties_réelles ou 0)."""
    if not deck or deck.get("type") != "exact" or deck["g"] < MIN_PARTIES_REEL:
        return score, 0
    penalite = note_deck(ids, stats, p0, None) - score if profil else 0.0
    reel = deck["w"] / deck["g"] - max(0.0, penalite)
    g = deck["g"]
    return (POIDS_ESTIMATION * score + g * reel) / (POIDS_ESTIMATION + g), g


def note_deck(ids, stats, p0, profil):
    total = 0.0
    for i in ids:
        wr = stats[i]["wr"] if i in stats and stats[i]["games"] >= MIN_PARTIES_CARTE else p0
        m = niveaux_manquants(i, profil)
        pen = PENALITE_NIVEAU * m + PENALITE_NIVEAU_EXTRA * max(0, m - 4)
        total += wr - pen
    return total / len(ids) + bonus_synergie(ids, _SYN["data"], _SYN["mode"])


def elixir_moyen(ids, stats, profil):
    couts = []
    for i in ids:
        c = (profil.get(i, {}).get("elixirCost") if profil else None) or stats.get(i, {}).get("elixir")
        if c:
            couts.append(c)
    return sum(couts) / len(couts) if couts else 0.0


def bonus_structure(avant, apres, stats):
    """Petit bonus quand le changement corrige une faiblesse de structure du deck (la note moyenne seule ne la voit pas)."""
    graves = {"air_zone", "air_cible", "air_fragile", "air_peu"}
    corrigees = (problemes_structure(avant, stats) & graves) - problemes_structure(apres, stats)
    return BONUS_FAIBLESSE * len(corrigees)


def ameliorer(ids, evo, stats, p0, profil, exclues=(), deck_connu=False):
    """Remplacements proposés : renvoie (nouveau_deck, [(sortant, entrant)]).
    `deck_connu` : le deck exact a déjà beaucoup de parties chez les meilleurs ; on exige alors un gain plus grand.
    On compare deux façons de faire : changer une carte puis une autre (glouton), ou les deux changements ensemble
    (une paire de cartes peut valoir plus que la somme de ses morceaux) ; on garde la meilleure."""
    cartes = list(ids)
    if profil:
        pool = {i for i, c in profil.items() if i not in cartes and manque(c) <= MAX_NIVEAUX_MANQUANTS}
    else:
        pool = set(stats)
    pool = {i for i in pool if i in stats and stats[i]["games"] >= MIN_PARTIES_CARTE and i not in exclues}

    def seuil(sortant):
        sous_niveau = bool(profil) and sortant in profil and manque(profil[sortant]) >= NIVEAUX_MANQUANTS_ALERTE
        return GAIN_MINIMUM if sous_niveau else (GAIN_MINIMUM_DECK_CONNU if deck_connu else GAIN_MINIMUM_NIVEAU_OK)

    # --- glouton
    glouton, evo_g, pool_g, nets = list(cartes), list(evo), set(pool), 0.0
    changements = []
    while len(changements) < NB_CHANGEMENTS:
        base = note_deck(glouton, stats, p0, profil)
        meilleur = None
        for pos, sortant in enumerate(glouton):
            if sortant not in stats:
                continue
            for entrant in pool_g:
                pen = penalite_remplacement(entrant, sortant, stats, glouton)
                if pen is None:
                    continue
                nouveau = glouton[:pos] + [entrant] + glouton[pos + 1:]
                if not coherent_apres_changement(glouton, nouveau, stats):
                    continue
                net = note_deck(nouveau, stats, p0, profil) - base - pen - (EVO_PERTE if evo_g[pos] else 0.0) + bonus_structure(glouton, nouveau, stats)
                if net >= seuil(sortant) and (meilleur is None or net > meilleur[0]):
                    meilleur = (net, pos, sortant, entrant)
        if not meilleur:
            break
        net, pos, sortant, entrant = meilleur
        glouton[pos] = entrant
        evo_g[pos] = False
        pool_g.discard(entrant)
        nets += net
        changements.append((sortant, entrant))

    # --- deux changements simultanés
    if NB_CHANGEMENTS >= 2:
        base = note_deck(cartes, stats, p0, profil)
        simples = []
        for pos, sortant in enumerate(cartes):
            if sortant not in stats:
                continue
            for entrant in pool:
                pen = penalite_remplacement(entrant, sortant, stats, cartes)
                if pen is not None:
                    simples.append((pos, sortant, entrant, pen))
        meilleure_paire = None
        for a in range(len(simples)):
            pa, sa, ea, qa = simples[a]
            for b in range(a + 1, len(simples)):
                pb, sb, eb, qb = simples[b]
                if pa == pb or ea == eb:
                    continue
                nouveau = list(cartes)
                nouveau[pa], nouveau[pb] = ea, eb
                if not coherent_apres_changement(cartes, nouveau, stats):
                    continue
                net = (note_deck(nouveau, stats, p0, profil) - base - qa - qb - (EVO_PERTE if evo[pa] else 0.0) - (EVO_PERTE if evo[pb] else 0.0) + bonus_structure(cartes, nouveau, stats))
                if net >= seuil(sa) + seuil(sb) and (meilleure_paire is None or net > meilleure_paire[0]):
                    meilleure_paire = (net, nouveau, [(sa, ea), (sb, eb)])
        if meilleure_paire and meilleure_paire[0] > nets + 0.002:
            return meilleure_paire[1], meilleure_paire[2]
    return glouton, changements


def optimiser_ensemble(decks_ids, evos, stats, p0, profil, nb_modifiables=None):
    """Améliore plusieurs decks de guerre à la fois, sans aucune carte en commun entre eux.

    Une carte déjà présente dans un des 4 decks ne peut pas être proposée dans un autre : les remplaçantes viennent
    uniquement des cartes libres. Les doublons de départ sont corrigés en priorité (ils pèsent plus lourd que tout gain).
    Comme pour un deck seul : une évolution peut être retirée si le deck est nettement mieux (pénalité EVO_PERTE), la structure
    du deck et la défense aérienne ne doivent pas se dégrader, et un remplacement « moins naturel » coûte un malus.
    On compare la recherche carte par carte (glouton) avec des départs où deux cartes d'un même deck changent ensemble
    (une paire peut valoir plus que la somme de ses morceaux) et on garde le meilleur résultat.
    Les decks au-delà de `nb_modifiables` (decks retrouvés dans l'historique) ne sont pas touchés.
    Renvoie (decks, changements) ; changement = (numéro_deck, carte_sortante, carte_entrante, None)."""
    n = len(decks_ids)
    nb_modifiables = n if nb_modifiables is None else nb_modifiables

    def doublons(ds):
        tous = [c for d in ds for c in d]
        return len(tous) - len(set(tous))

    def objectif(ds):
        return sum(note_deck(d, stats, p0, profil) for d in ds) - 1.0 * doublons(ds)

    depart = [list(d) for d in decks_ids]
    evos0 = [list(e) for e in evos]
    utilisees = {c for d in depart for c in d}
    if profil:
        pool0 = {i for i, c in profil.items() if i not in utilisees and manque(c) <= MAX_NIVEAUX_MANQUANTS}
    else:
        pool0 = set(stats) - utilisees
    pool0 = {i for i in pool0 if i in stats and stats[i]["games"] >= MIN_PARTIES_CARTE}
    limite = NB_CHANGEMENTS + (2 if doublons(depart) else 0)
    obj0 = objectif(depart)

    def lancer(paire=None):
        """Une recherche complète, éventuellement démarrée par un échange de deux cartes dans un même deck.
        Renvoie (valeur, decks, changements) ; valeur = gain d'objectif moins les malus payés."""
        decks = [list(d) for d in depart]
        evos = [list(e) for e in evos0]
        pool = set(pool0)
        nb = [0] * n
        changements, cout = [], 0.0
        if paire:
            k, echanges, malus = paire
            for pos, y in echanges:
                changements.append((k, decks[k][pos], y, None))
                decks[k][pos] = y
                evos[k][pos] = False
                pool.discard(y)
            nb[k] += 2
            cout += malus
        for _ in range(4 * n):
            courant = objectif(decks)
            meilleur = None
            for k in range(min(n, nb_modifiables)):
                if nb[k] >= limite:
                    continue
                for pos in range(8):
                    x = decks[k][pos]
                    for y in pool:
                        pen = penalite_remplacement(y, x, stats, decks[k])
                        if pen is None:
                            continue
                        avant_k = list(decks[k])
                        decks[k][pos] = y
                        gain = objectif(decks) - courant - pen - (EVO_PERTE if evos[k][pos] else 0.0)
                        ok = coherent_apres_changement(avant_k, decks[k], stats)
                        decks[k][pos] = x
                        if ok and gain >= GAIN_MINIMUM and (meilleur is None or gain > meilleur[0]):
                            meilleur = (gain, k, pos, y, pen + (EVO_PERTE if evos[k][pos] else 0.0))
            if not meilleur:
                break
            _, k, pos, y, malus = meilleur
            x = decks[k][pos]
            decks[k][pos] = y
            evos[k][pos] = False
            pool.discard(y)
            nb[k] += 1
            cout += malus
            changements.append((k, x, y, None))
        return objectif(decks) - obj0 - cout, decks, changements

    meilleur_resultat = lancer()
    # départs « deux changements d'un coup » : la meilleure paire de chaque deck modifiable
    for k in range(min(n, nb_modifiables)):
        if limite < 2:
            break
        simples = []
        for pos, x in enumerate(depart[k]):
            for y in pool0:
                pen = penalite_remplacement(y, x, stats, depart[k])
                if pen is not None:
                    simples.append((pos, y, pen + (EVO_PERTE if evos0[k][pos] else 0.0)))
        base_k = note_deck(depart[k], stats, p0, profil)
        meilleure = None
        for a in range(len(simples)):
            pa, ya, qa = simples[a]
            for b in range(a + 1, len(simples)):
                pb, yb, qb = simples[b]
                if pa == pb or ya == yb:
                    continue
                nouveau = list(depart[k])
                nouveau[pa], nouveau[pb] = ya, yb
                if not coherent_apres_changement(depart[k], nouveau, stats):
                    continue
                gain = note_deck(nouveau, stats, p0, profil) - base_k - qa - qb
                if gain >= 2 * GAIN_MINIMUM and (meilleure is None or gain > meilleure[0]):
                    meilleure = (gain, [(pa, ya), (pb, yb)], qa + qb)
        if meilleure:
            essai = lancer((k, meilleure[1], meilleure[2]))
            if essai[0] > meilleur_resultat[0] + 0.002:
                meilleur_resultat = essai
    _, decks, changements = meilleur_resultat
    return decks, changements


def decks_recents(tag, mode):
    """Decks joués par le joueur dans ses combats récents du mode (l'API ne garde que 25 combats).
    Renvoie une liste de {"ids", "slots", "n", "rang"}, du plus joué au moins joué (à égalité, du plus récent)."""
    if not tag:
        return []
    combats = api_get(f"/players/{enc(tag)}/battlelog") or []
    vus = {}
    for rang, b in enumerate(combats):                      # du plus récent au plus ancien
        if b.get("type") not in MODES[mode]["types"]:
            continue
        eq = (b.get("team") or [None])[0]
        cartes = (eq or {}).get("cards") or []
        ids = [c["id"] for c in cartes]
        if len(ids) != 8 or len(set(ids)) != 8:
            continue
        e = vus.setdefault(tuple(sorted(ids)), {"ids": ids, "slots": [slot_carte(c) for c in cartes],
                                                "n": 0, "rang": rang})
        e["n"] += 1
    return sorted(vus.values(), key=lambda e: (-e["n"], e["rang"]))


def autres_decks_guerre(tag, decks_colles, combien):
    """Retrouve les autres decks de guerre du joueur dans ses combats récents.
    On ne garde que des decks sans carte commune avec les decks collés ni entre eux."""
    if combien <= 0:
        return []
    interdites = {c for d in decks_colles for c in d}
    choisis = []
    for e in decks_recents(tag, "gdc"):
        if interdites & set(e["ids"]):
            continue
        choisis.append(e["ids"])
        interdites |= set(e["ids"])
        if len(choisis) == combien:
            break
    return choisis


def decks_du_joueur(mode, tag):
    """Demande sans lien : on lit le ou les decks dans les combats récents du joueur.
    Renvoie (decks[(ids, slots, tt)], note) ou lève ValueError."""
    nom_mode = MODES[mode]["nom"]
    recents = decks_recents(tag, mode)
    if mode == "gdc":
        interdites, choisis = set(), []
        for e in recents:
            if interdites & set(e["ids"]):
                continue
            choisis.append((e["ids"], e["slots"], TT_DEFAUT))
            interdites |= set(e["ids"])
            if len(choisis) == 4:
                break
        if not choisis:
            raise ValueError(f"Je ne trouve aucun combat de guerre récent pour {tag}. L'historique ne garde que les 25 derniers combats : "
                             "colle plutôt le lien « Copier le deck » de tes decks de guerre.")
        n = len(choisis)
        return choisis, (f"J'ai retrouvé {n} deck{'s' if n > 1 else ''} de guerre dans tes derniers combats "
                         f"(sans carte en commun).")
    if recents:
        e = min(recents, key=lambda e: e["rang"])            # le deck du combat le plus récent
        return [(e["ids"], e["slots"], TT_DEFAUT)], f"Deck lu dans ton dernier combat en {nom_mode}."
    p = api_get(f"/players/{enc(tag)}")
    cartes = (p or {}).get("currentDeck") or []
    ids = [c["id"] for c in cartes]
    if len(ids) == 8 and len(set(ids)) == 8:
        return [(ids, [0] * 8, TT_DEFAUT)], "Aucun combat récent dans ce mode : j'ai pris ton deck actuel (sans ses évolutions)."
    raise ValueError(f"Je ne trouve pas de deck pour {tag}. Vérifie ton tag, ou colle le lien « Copier le deck ».")


def defense_aerienne(ids, stats):
    """Nombre de cartes du deck capables de toucher les airs (None si les noms ne sont pas tous connus)."""
    noms = [stats[i]["name"] for i in ids if i in stats]
    if len(noms) < len(ids):
        return None
    return sum(1 for n in noms if n in ANTI_AIR)


# Troupes qui défendent les airs mais meurent toutes à un petit sort (Flèches, Zap, Bûche) : une défense aérienne bâtie là-dessus est fragile
FRAGILES_PETIT_SORT = {"Minion Horde", "Bats", "Skeleton Dragons", "Archers", "Dart Goblin", "Firecracker", "Magic Archer", "Princess",
                       "Zappies", "Spear Goblins", "Goblin Gang", "Minions", "Phoenix"}
TEXTE_PROBLEME = {
    "air_fragile": "défense aérienne fragile : toutes tes réponses aux airs meurent au même petit sort (Flèches, Zap)",
    "air_peu": "une seule troupe ou un seul bâtiment pour défendre les airs (le reste ne repose que sur des sorts)",
    "victoire": "aucune carte de victoire reconnue",
    "sorts0": "aucun sort",
    "sorts4": "plus de 3 sorts (peu de troupes pour défendre)",
    "sol": "peu de cartes pour défendre au sol (moins de 4 troupes ou bâtiments)",
    "elixir": "élixir moyen très bas ou très haut",
    "air_zone": "aucune réponse à dégâts de zone contre les airs (nuées, Ballon accompagné)",
    "air_cible": "peu de dégâts ciblés contre un gros air (Ballon, Meute de lave)",
}


def problemes_structure(ids, stats):
    """Les faiblesses de structure d'un deck (ensemble de clés de TEXTE_PROBLEME) ; vide si on ne connaît pas les 8 cartes."""
    noms = [stats[i]["name"] for i in ids if i in stats]
    if len(noms) < 8:
        return set()
    res = set()
    if not any(n in CARTES_VICTOIRE for n in noms):
        res.add("victoire")
    nb_sorts = sum(1 for n in noms if role(n) == "sort")
    if nb_sorts == 0:
        res.add("sorts0")
    elif nb_sorts > 3:
        res.add("sorts4")
    if sum(1 for n in noms if role(n) in ("troupe", "batiment")) < 4:
        res.add("sol")
    couts = [stats[i]["elixir"] for i in ids if stats[i].get("elixir")]
    if len(couts) == 8 and not 2.4 <= sum(couts) / 8 <= 4.6:
        res.add("elixir")
    if not any(n in ZONE_AIR for n in noms):
        res.add("air_zone")
    if not any(n in CIBLE_AIR for n in noms):
        res.add("air_cible")
    repondants = [n for n in noms if (n in ZONE_AIR or n in CIBLE_AIR or n in ANTI_AIR) and role(n) in ("troupe", "batiment")]
    fragile = bool(repondants) and all(n in FRAGILES_PETIT_SORT for n in repondants)
    if fragile:
        res.add("air_fragile")
    elif len(repondants) == 1:
        res.add("air_peu")
    return res


def coherent_apres_changement(avant, apres, stats):
    """Un changement ne doit ni faire passer la défense aérienne sous le minimum, ni créer une nouvelle faiblesse de structure
    (carte de victoire, sorts, défense au sol, élixir, réponses aux airs). Une faiblesse déjà présente n'est pas bloquante."""
    a, b = defense_aerienne(avant, stats), defense_aerienne(apres, stats)
    if a is not None and b is not None and b < min(a, MIN_ANTI_AIR):
        return False
    return not (problemes_structure(apres, stats) - problemes_structure(avant, stats))


def points_attention(ids, stats, profil):
    noms = [stats[i]["name"] for i in ids if i in stats]
    notes = []
    if noms and not any(n in CARTES_VICTOIRE for n in noms):
        notes.append("aucune carte de victoire détectée")
    da = defense_aerienne(ids, stats)
    if da is not None and da < MIN_ANTI_AIR:
        notes.append("peu de défense contre les airs (Ballon, Meute de lave, dragons)")
    nb_sorts = sum(1 for n in noms if n in SORTS)
    if nb_sorts == 0:
        notes.append("aucun sort")
    elif nb_sorts > 3:
        notes.append(f"beaucoup de sorts ({nb_sorts})")
    el = elixir_moyen(ids, stats, profil)
    if el and el < 2.6:
        notes.append(f"élixir moyen très bas ({el:.1f})")
    elif el > 4.4:
        notes.append(f"élixir moyen très élevé ({el:.1f})")
    rares = [nom_fr(stats[i]["name"]) if i in stats else f"carte {i}" for i in ids if i not in stats or stats[i]["games"] < MIN_PARTIES_CARTE]
    if rares:
        notes.append("peu de données sur " + ", ".join(rares))
    return notes


def etiquette(score, p0):
    ecart = 100 * (score - p0)
    if ecart >= 1.5:
        return "🟢 Très bon deck"
    if ecart >= 0.7:
        return "🟢 Bon deck"
    if ecart > -0.7:
        return "🟡 Dans la moyenne"
    if ecart > -1.5:
        return "🟠 Un peu faible"
    return "🔴 Faible"


# ========================
# 🔹 Lecture de la demande
# ========================
CONSIGNES = """🔎 **ANALYSE DE DECK**

1️⃣ Copie ton deck dans le jeu (bouton « Copier le deck »)
2️⃣ Colle-le ici, avec le mode écrit dans ton message (avant ou après le lien) :
• `gdc` = guerre de clan
• `voie` = voie des trophées
• rien = classé (par défaut)
Exemple : `gdc` puis ton message copié
3️⃣ Le bot répond sous ton message en 5-10 min. Un ✅ = demande prise en compte.

⚔️ **En guerre** : colle le ou les decks à améliorer (`gdc` avant). Le bot retrouve tes autres decks de guerre grâce à ton tag et n'utilise aucune de leurs cartes. Si tu veux tout contrôler, colle les 4 decks dans le même message.

📋 **Tu reçois** :
• la note estimée du deck et le winrate de chaque carte
• les points faibles
• jusqu'à 2 cartes à remplacer (niveaux et élixir avant/après)
• un lien pour copier le deck amélioré

🆔 **Sans lien** : écris juste ton tag, avec le mode : `gdc #TAG`, `voie #TAG`, `classe #TAG` ou `#TAG` (classé). Le bot lit ton deck dans tes derniers combats.

💡 Le lien contient ton tag : le bot connaît le niveau de tes cartes. C'est une estimation, pas une garantie. En guerre, données du jeudi au lundi seulement. Hors guerre, seul le premier deck du message est analysé ; en guerre, jusqu'à 4."""

AIDE = ("Utilise : `!deck <mode> <lien du deck>`\n"
        "Modes : `gdc` (guerre), `classe` (Parcours des légendes), `voie` (voie des trophées).\n"
        "Le lien s'obtient dans le jeu avec « Copier le deck ». Sans lien, écris ton tag : `gdc #TAG`.")


def lire_un_lien(url):
    """Lit un lien « Copier le deck » : renvoie (ids, slots, tt, tag) ou None."""
    m_deck = re.search(r"deck=([\d;]+)", url)
    if not m_deck:
        return None
    ids = [int(x) for x in m_deck.group(1).split(";") if x]
    m_slots = re.search(r"slots=([\d;]+)", url)
    slots = [int(x) for x in m_slots.group(1).split(";") if x] if m_slots else []
    if len(slots) != 8:
        slots = [0] * 8
    m_tt = re.search(r"tt=(\d+)", url)
    m_id = re.search(r"[?&]id=([0-9a-z]+)", url)
    return ids, slots, int(m_tt.group(1)) if m_tt else None, ("#" + m_id.group(1).upper()) if m_id else None


def lire_demande(contenu):
    """Renvoie (mode, decks, tag, mode_devine) ; decks = liste de (ids, slots, tt). Lève ValueError avec un message."""
    texte = sans_accents(contenu)
    liens = re.findall(r"https?://\S+", texte) or [texte]
    decks, tag, vus = [], None, set()
    for lien in liens:
        lu = lire_un_lien(lien)
        if not lu:
            continue
        ids, slots, tt, t = lu
        if len(ids) != 8 or len(set(ids)) != 8:
            raise ValueError("Chaque lien doit contenir 8 cartes différentes. " + AIDE)
        if tuple(ids) in vus:
            continue
        vus.add(tuple(ids))
        decks.append((ids, slots, tt))
        tag = tag or t
    if not decks:
        m_tag = re.search(r"#([0-9a-z]{3,15})\b", texte)
        if not m_tag:
            raise ValueError("Je ne trouve pas de deck dans ton message. " + AIDE)
        tag = "#" + m_tag.group(1).upper()
        texte = texte.replace(m_tag.group(0), " ")
    avant_lien = re.sub(r"https?://\S+", " ", texte)
    mode, devine = None, False
    for mot in re.findall(r"[a-z]+", avant_lien.replace("!deck", " ")):
        if mot in ALIAS:
            mode = ALIAS[mot]
            break
    if mode is None:
        mode, devine = MODE_PAR_DEFAUT, True
    return mode, decks[:4], tag, devine


CHAMPIONS = {"Little Prince", "Archer Queen", "Golden Knight", "Skeleton King", "Mighty Miner", "Monk",
             "Boss Bandit", "Spirit Empress", "Goblin Machine", "Goblinstein"}


def est_champion(cid, stats, profil):
    nom = (stats.get(cid) or {}).get("name") or ((profil or {}).get(cid) or {}).get("name") or ""
    rarete = str(((profil or {}).get(cid) or {}).get("rarity", "")).lower()
    return nom in CHAMPIONS or rarete == "champion"


def formes_agregees(mode):
    agg = {}
    for jour in charger_decks()["formes"].values():
        for cid, fm in (jour.get(mode) or {}).items():
            a = agg.setdefault(int(cid), {})
            for f, (g, w) in fm.items():
                e = a.setdefault(f, [0, 0])
                e[0] += g
                e[1] += w
    return agg


def delta_forme(agg, cid, f):
    """Écart de winrate (lissé) entre la carte jouée dans la forme f et normale ; None sans assez de données."""
    a = agg.get(cid) or {}
    n, x = a.get("n"), a.get(f)
    if not n or not x or n[0] < FORME_MIN_PARTIES or x[0] < FORME_MIN_PARTIES:
        return None
    return (x[1] / x[0] - n[1] / n[0]) * x[0] / (x[0] + K_FORME)


def evolution_possedee(cid, profil, slots_user):
    if profil and cid in profil and evolution_debloquee(profil[cid]):
        return True
    return slots_user.get(cid) == 1


def hero_possede(cid, profil, slots_user):
    if slots_user.get(cid) == 2:
        return True
    c = (profil or {}).get(cid) or {}
    if hero_debloque(c):
        return True
    return any("hero" in k.lower() and not isinstance(v, (dict, list)) and v for k, v in c.items())


def formes_non_possedees(ids, slots, profil):
    """Cartes que tu joues en évolution alors que ton profil n'indique pas que tu l'as (seulement si le profil donne l'info)."""
    if not profil or not any("evolutionLevel" in c for c in profil.values()):
        return []
    return [i for p, i in enumerate(ids) if slots[p] == 1 and i in profil and not evolution_debloquee(profil[i])]


def meilleure_version(cartes, slots_user, profil, stats, mode):
    """Pour un jeu de 8 cartes : quelles cartes jouer en évolution (2 emplacements) et en héros (2 emplacements),
    parmi celles que tu possèdes dans cette forme, d'après le winrate de chaque forme chez les meilleurs joueurs.
    Renvoie {slots: {id: 1|2}, evo, hero, donnees}. Les champions sont toujours en héros."""
    import itertools
    agg = formes_agregees(mode)
    forces = [c for c in cartes if est_champion(c, stats, profil)][:2]
    evo_ok = [c for c in cartes if c not in forces and evolution_possedee(c, profil, slots_user)]
    hero_ok = [c for c in cartes if c not in forces and hero_possede(c, profil, slots_user)]

    def valeur(c, f):
        dlt = delta_forme(agg, c, f)
        if dlt is not None:
            return dlt, True
        return (0.002 if slots_user.get(c) == (1 if f == "e" else 2) else 0.0), False       # sans données : on garde ce que tu joues déjà

    meilleur = None
    for ne in range(0, min(2, len(evo_ok)) + 1):
        for evo in itertools.combinations(evo_ok, ne):
            libres = [c for c in hero_ok if c not in evo]
            for nh in range(0, min(2 - len(forces), len(libres)) + 1):
                for hero in itertools.combinations(libres, nh):
                    total, donnees = 0.0, False
                    for c in evo:
                        v, d_ = valeur(c, "e")
                        total += v
                        donnees = donnees or d_
                    for c in hero:
                        v, d_ = valeur(c, "h")
                        total += v
                        donnees = donnees or d_
                    if meilleur is None or total > meilleur[0] + 1e-9:
                        meilleur = (total, list(evo), forces + list(hero), donnees)
    total, evo, hero, donnees = meilleur
    observe = None
    if mode in ("classe", "voie"):
        # Winrate réel de ce deck selon ses formes : on prend la combinaison la mieux classée chez les meilleurs
        # (au moins 15 parties, que tu possèdes dans ces formes) ; sinon on garde le choix carte par carte ci-dessus.
        meilleur_obs = None
        for cfg, (g, w) in configs_observees(cartes, mode, ignorer=set(forces)).items():
            e_ = [c for c, f in cfg if f == "e"]
            h_ = [c for c, f in cfg if f == "h"]
            if g < MIN_PARTIES_DECK_FORME or len(e_) > 2 or len(h_) + len(forces) > 2:
                continue
            if any(c not in evo_ok for c in e_) or any(c not in hero_ok for c in h_):
                continue
            sc = _wilson(g, w)
            if meilleur_obs is None or sc > meilleur_obs[0]:
                meilleur_obs = (sc, e_, h_, g, w)
        if meilleur_obs:
            _, e_, h_, g, w = meilleur_obs
            observe = {"g": g, "w": w}
            evo, hero, donnees = e_, forces + h_, True
    sl = {c: 1 for c in evo}
    sl.update({c: 2 for c in hero})
    return {"slots": sl, "evo": evo, "hero": hero, "gain": total, "donnees": donnees, "observe": observe}


def version_et_lien(cartes, mode, profil, stats, evo_de, tt):
    """Le lien « Copier ce deck » avec la meilleure version (évolutions / héros) et une ligne qui l'explique."""
    mv = meilleure_version(cartes, evo_de, profil, stats, mode) if mode in ("classe", "voie") else None
    slots = [(mv["slots"].get(c, 0) if mv else evo_de.get(c, 0)) for c in cartes]
    lien = lien_deck_ordonne(cartes, slots, tt, stats, profil)
    ligne = None
    if mv and (mv["evo"] or mv["hero"]):
        morceaux = []
        if mv["evo"]:
            morceaux.append("évolutions " + " + ".join(nom_fr(stats[c]["name"]) if c in stats else str(c) for c in mv["evo"]))
        if mv["hero"]:
            morceaux.append("héros " + " + ".join(nom_fr(stats[c]["name"]) if c in stats else str(c) for c in mv["hero"]))
        ligne = "✨ Meilleure version : " + " · ".join(morceaux)
        if mv.get("observe"):
            o = mv["observe"]
            ligne += f" (`{100 * o['w'] / o['g']:.1f}%` sur {o['g']} parties chez les meilleurs)"
    return lien, ligne


def lien_deck_ordonne(cartes, slots, tt, stats, profil):
    """Lien « Copier le deck » valide : les cartes à évolution gardent les deux premiers emplacements (avec leur drapeau),
    et le champion (Petit prince...) est placé en 3ᵉ position, sinon le jeu refuse de coller le deck."""
    slot_de = {c: (slots[p] if p < len(slots) else 0) for p, c in enumerate(cartes)}
    for c in cartes:
        if est_champion(c, stats, profil):
            slot_de[c] = 2                                   # un champion se joue toujours en héros
    evos = [c for c in cartes if slot_de.get(c) == 1][:2]
    heros = [c for c in cartes if slot_de.get(c) == 2][:2]
    autres = [c for c in cartes if c not in evos and c not in heros]
    ordre = list(evos)
    while len(ordre) < 2 and autres:                         # emplacements 1-2 : évolutions, sinon cartes normales
        ordre.append(autres.pop(0))
    ordre += heros
    while len(ordre) < 4 and autres:                         # emplacements 3-4 : héros, sinon cartes normales
        ordre.append(autres.pop(0))
    ordre += autres
    return lien_deck(ordre, [slot_de.get(c, 0) for c in ordre], tt)


def lien_deck(ids, slots, tt):
    lien = f"https://link.clashroyale.com/fr?clashroyale://copyDeck?deck={';'.join(str(i) for i in ids)}"
    lien += f"&slots={';'.join(str(s) for s in slots)}"
    if tt:
        lien += f"&tt={tt}"
    return lien


# ========================
# 🔹 Réponse
# ========================
_CACHE_DIRECT = {}


def donnees_du_mode(mode):
    """Données stockées si elles suffisent, sinon lecture en direct chez les meilleurs joueurs.
    Renvoie (data, source) ; data vaut None si le classement est introuvable."""
    data = charger_donnees(mode)
    if sum(j["b"] for j in data["days"].values()) >= MIN_COMBATS_MODE:
        return data, "stockees"
    if mode not in _CACHE_DIRECT:
        tags = joueurs_a_lire(mode)
        if not tags:
            _CACHE_DIRECT[mode] = (None, "introuvable")
        else:
            direct = {"version": 1, "last": {}, "cards": {}, "days": {}}
            collecter(mode, tags, direct)
            _CACHE_DIRECT[mode] = (direct, "direct")
    return _CACHE_DIRECT[mode]


def age_donnees(data):
    """Nombre de jours depuis le dernier combat enregistré (None si on ne sait pas)."""
    jours = [j for j in (data or {}).get("days", {})]
    if not jours:
        return None
    try:
        dernier = datetime.date.fromisoformat(max(jours))
    except ValueError:
        return None
    return (aujourdhui_utc() - dernier).days


def assembler(sections, limite=4000):
    """Assemble les sections en gardant les blocs entiers : une section qui ne rentre plus est laissée de côté
    (jamais coupée en plein milieu, ce qui casserait un lien « Copier le deck »)."""
    garde, taille = [], 0
    for k, sec in enumerate(sections):
        ajout = len(sec) + (2 if garde else 0)
        if taille + ajout > limite and k >= 2:
            continue
        garde.append(sec)
        taille += ajout
    return "\n\n".join(garde)[:limite]


MIN_PARTIES_DECK_FIABLE = 30      # au moins 30 parties du deck complet pour que sa confiance soit « élevée »


def configs_observees(cartes, mode, ignorer=()):
    """Pour exactement ces 8 cartes : chaque combinaison de formes vue chez les meilleurs -> [parties, victoires].
    Les formes des cartes de `ignorer` (champions, toujours en héros) ne comptent pas."""
    cle = set(cartes)
    res = {}
    for jour in charger_decks().get("decks_formes", {}).values():
        for k, (g, w) in (jour.get(mode) or {}).items():
            ids, f = lire_cle_deck_formes(k)
            if set(ids) != cle:
                continue
            cfg = tuple(sorted((c, x) for c, x in f.items() if c not in ignorer))
            e = res.setdefault(cfg, [0, 0])
            e[0] += g
            e[1] += w
    return res


def forme_deck_observee(ids, formes, mode):
    """Ton deck avec EXACTEMENT tes évolutions et héros, chez les meilleurs : {"g","w","bas","haut"} ou None (moins de 15 parties)."""
    if mode not in ("classe", "voie") or formes is None:
        return None
    cfg = tuple(sorted((c, f) for c, f in formes.items() if c in set(ids) and f != "n"))
    g, w = configs_observees(ids, mode).get(cfg, [0, 0])
    if g < MIN_PARTIES_DECK_FORME:
        return None
    bas, haut = _wilson_bornes(g, w)
    return {"g": g, "w": w, "bas": bas, "haut": haut}


def stats_deck_complet(ids, mode):
    """Ce que les meilleurs joueurs ont VRAIMENT obtenu avec ce deck de 8 cartes (pas une déduction à partir des cartes).
    Renvoie None si le mode n'a pas ces données (guerre) ou si le deck n'a jamais été vu, sinon
    {"g", "w", "bas", "haut", "type"} ; type = "exact" (même 8 cartes) ou "proche" (decks à une seule carte d'écart, regroupés)."""
    if mode not in ("classe", "voie"):
        return None
    cle = ",".join(str(i) for i in sorted(ids))
    moi = set(ids)
    exact, proche = [0, 0], [0, 0]
    for jour in charger_decks()["days"].values():
        for k, (g, w) in (jour.get(mode) or {}).items():
            if k == cle:
                exact[0] += g
                exact[1] += w
            elif len(moi & {int(x) for x in k.split(",")}) >= 7:
                proche[0] += g
                proche[1] += w
    if exact[0] >= MIN_PARTIES_DECK:
        g, w, type_ = exact[0], exact[1], "exact"
    elif exact[0] + proche[0] >= MIN_PARTIES_DECK:
        g, w, type_ = exact[0] + proche[0], exact[1] + proche[1], "proche"
    else:
        return None
    bas, haut = _wilson_bornes(g, w)
    return {"g": g, "w": w, "bas": bas, "haut": haut, "type": type_}


def niveau_confiance(ids, stats, combats, deck=None):
    """Confiance dans l'estimation : faible / moyenne / élevée.
    Les parties de chaque carte ne suffisent pas : le winrate de 8 cartes n'est pas celui du deck. « Élevée » demande donc aussi
    d'avoir vu ce deck (ou ses variantes) au moins 30 fois chez les meilleurs joueurs, avec un intervalle de confiance assez étroit."""
    parties = [stats[i]["games"] if i in stats else 0 for i in ids]
    if min(parties) < MIN_PARTIES_CARTE:
        return "faible"
    if (min(parties) >= 5 * MIN_PARTIES_CARTE and combats >= 3 * MIN_COMBATS_MODE and deck
            and deck["g"] >= MIN_PARTIES_DECK_FIABLE and deck["haut"] - deck["bas"] <= 0.30):
        return "élevée"
    return "moyenne"


def ligne_forme_deck(fd):
    """Une ligne sur le deck avec ses formes exactes (évolutions / héros), ou chaîne vide."""
    if not fd:
        return ""
    return (f"avec tes évolutions / héros exacts : `{100 * fd['w'] / fd['g']:.1f}%` sur {fd['g']} parties "
            f"(intervalle `{100 * fd['bas']:.0f}`–`{100 * fd['haut']:.0f}%`)")


def formes_de(slots):
    """{id: slot 0/1/2} -> {id: 'n'/'e'/'h'}."""
    return {c: {1: "e", 2: "h"}.get(v, "n") for c, v in (slots or {}).items()}


def ligne_confiance_deck(deck, mode):
    """Une ligne qui dit ce qu'on sait du deck complet, avec son intervalle de confiance."""
    if deck is None:
        if mode in ("classe", "voie"):
            return "deck complet jamais ou presque jamais vu chez les meilleurs joueurs : estimation faite à partir des cartes, sans intervalle de confiance"
        return "pas de données sur les decks complets dans ce mode : estimation faite à partir des cartes, sans intervalle de confiance"
    base = "ton deck exact" if deck["type"] == "exact" else "tes cartes à une carte près"
    return (f"{base} chez les meilleurs : `{100 * deck['w'] / deck['g']:.1f}%` sur {deck['g']} parties "
            f"(intervalle `{100 * deck['bas']:.0f}`–`{100 * deck['haut']:.0f}%`)")


def embed_image_deck(pieces, nom, titre, ids, evo_de, profil, couleur=3447003):
    """Embed « image du deck » (8 cartes + niveaux si on connaît le profil). `pieces` : dict {nom_fichier: octets} à joindre
    au message. Renvoie None si l'image n'a pas pu être faite (le texte de la réponse suffit alors)."""
    try:
        images_cartes.charger_catalogue(api_get)
        cartes = [{"id": i, "forme": {1: "e", 2: "h"}.get(evo_de.get(i, 0), "n"),
                   "niveau": niveau_jeu(profil[i]) if profil and i in profil else None} for i in ids]
        png = images_cartes.bande(cartes, avec_niveau=bool(profil))
    except Exception as e:                       # une image ratée ne doit jamais bloquer la réponse
        print(f"[Image] deck sans image : {e}", file=sys.stderr)
        return None
    if not png:
        return None
    pieces[nom] = png
    return {"title": titre, "color": couleur, "image": {"url": f"attachment://{nom}"}}


class _Redaction:
    """Outils partagés par les parties de l'analyse d'un deck (noms des cartes, formes jouées, blocs « deck + image »).
    `blocs` et `sections` sont remplis au fur et à mesure par les fonctions _partie_... de construire_reponse."""

    def __init__(self, mode, stats, p0, profil, evo_de, images, titres_images):
        self.mode, self.stats, self.p0, self.profil, self.evo_de = mode, stats, p0, profil, evo_de
        self.images, self.titres_images = images, titres_images
        self.blocs = []                              # blocs « deck + image » (embeds séparés) quand les images marchent
        self.sections = []
        self._formes = {}

    def nom_carte(self, i, avec_niveau=True):
        stats, profil = self.stats, self.profil
        nom = nom_fr(stats[i]["name"]) if i in stats else f"carte {i}"
        if profil and i in profil and avec_niveau:
            nom += f" (niv. {niveau_jeu(profil[i])}/16)"
        return nom

    def slots_pour(self, cartes_b):
        """Forme jouée par chaque carte d'un deck proposé (1 = évolution, 2 = héros), la même que dans le lien « Copier ce deck ».
        Les champions (toujours en héros) sont laissés à 0 : leur image normale est déjà la bonne."""
        mode, stats, profil, evo_de, _formes = self.mode, self.stats, self.profil, self.evo_de, self._formes
        cle = tuple(cartes_b)
        if cle not in _formes:
            try:
                sl = dict(meilleure_version(list(cartes_b), evo_de, profil, stats, mode)["slots"]) if mode in ("classe", "voie") else {}
            except Exception:
                sl = {}
            if mode not in ("classe", "voie"):
                sl = {c: evo_de.get(c, 0) for c in cartes_b}
            _formes[cle] = {c: (0 if est_champion(c, stats, profil) else sl.get(c, 0)) for c in cartes_b}
        return _formes[cle]

    def avec_forme(self, i, sl):
        """Nom français de la carte, suivi de (Evo) ou (Héros) si elle est jouée sous cette forme."""
        return self.nom_carte(i, False) + {1: " (Evo)", 2: " (Héros)"}.get(sl.get(i, 0), "")

    def bloc(self, titre, corps, cartes_b, couleur=3447003):
        """Un bloc de l'analyse qui concerne un autre deck : embed avec l'image de ses 8 cartes si possible,
        sinon simple section de texte dans l'embed principal."""
        images, titres_images, blocs = self.images, self.titres_images, self.blocs
        if images is not None and (titres_images is None or titre.startswith(titres_images)):
            e = embed_image_deck(images, f"bloc{len(blocs) + 1}.png", titre, cartes_b, self.slots_pour(cartes_b), self.profil, couleur)
            if e:
                e["description"] = corps[:4000]
                blocs.append(e)
                return
        self.sections.append(f"**{titre}**\n{corps}")

    def details(self, cartes_b, avec_estime=True):
        """Lignes communes à tout deck proposé : winrate estimé, élixir moyen, synergies."""
        stats, p0, profil, mode = self.stats, self.p0, self.profil, self.mode
        l = []
        if avec_estime:
            l.append(f"📊 estimé `≈{100 * note_deck(cartes_b, stats, p0, profil):.1f}%`")
        l.append(f"💧 élixir moyen `{elixir_moyen(cartes_b, stats, profil):.1f}`")
        syn = lignes_synergie(cartes_b, _SYN["data"], mode, lambda i: self.nom_carte(i, False), formes_de(self.slots_pour(cartes_b)))
        if syn:
            l.append("🔗 **Synergies**\n" + "\n".join(syn))
        return l


def _partie_tes_cartes(ctx):
    """Résumé du deck (winrate estimé, élixir, confiance), winrate de chaque carte, synergies et points d'attention."""
    absentes, combats, data, deck_complet, deck_forme, devine, el_avant, evo, formes_moi, ids, mode, nom_carte, nom_mode, note_auto, p0, profil, score, sections, slots, source, stats = ctx.absentes, ctx.combats, ctx.data, ctx.deck_complet, ctx.deck_forme, ctx.devine, ctx.el_avant, ctx.evo, ctx.formes_moi, ctx.ids, ctx.mode, ctx.nom_carte, ctx.nom_mode, ctx.note_auto, ctx.p0, ctx.profil, ctx.score, ctx.sections, ctx.slots, ctx.source, ctx.stats
    lignes = []
    for pos, i in enumerate(ids):
        s = stats.get(i)
        if s and s["games"] >= MIN_PARTIES_CARTE:
            lignes.append(f"{nom_carte(i)}{' ✨' if evo[pos] else ''} — `{100 * s['wr']:.1f}%`")
        else:
            lignes.append(f"{nom_carte(i)}{' ✨' if evo[pos] else ''} — peu de données")
    retenu, g_reel = winrate_retenu(ids, score, deck_complet, stats, p0, profil)
    if g_reel:
        tete = (f"**{etiquette(retenu, p0)}** · winrate `≈{100 * retenu:.1f}%` (moyenne du mode : `{100 * p0:.1f}%`)\n"
                f"-# Mélange du **vrai** résultat de ce deck chez les meilleurs ({g_reel} parties) et de l'estimation à partir des cartes "
                f"(`≈{100 * score:.1f}%`) ; plus le deck a de parties, plus le vrai résultat compte")
    else:
        tete = f"**{etiquette(score, p0)}** · winrate estimé `≈{100 * score:.1f}%` (moyenne du mode : `{100 * p0:.1f}%`)"
    sections += [tete + f"\n💧 Élixir moyen : `{el_avant:.1f}`\n-# {combats} combats analysés · {nom_mode} · confiance {niveau_confiance(ids, stats, combats, deck_complet)}"
                + f"\n-# {ligne_confiance_deck(deck_complet, mode)}"
                + (f"\n-# {ligne_forme_deck(deck_forme)}" if deck_forme else "")
                + (f"\n-# {note_auto}" if note_auto else "")
                + (f"\n-# ⚠️ Données anciennes : dernier combat enregistré il y a {age} jours." if (age := age_donnees(data)) is not None and age >= 2 and source == "stockees" else "")
                + (" · données lues en direct" if source == "direct" else "")
                + (f"\n-# Mode non précisé : j'ai pris « {nom_mode} ». Pour un autre mode, écris `gdc` ou `voie` avant le lien." if devine else ""),
                "**🧩 Tes cartes** (winrate de chaque carte dans ce mode)\n" + "\n".join(lignes)]
    notes = points_attention(ids, stats, profil)
    notes += [f"structure : {TEXTE_PROBLEME[k]}" for k in sorted(problemes_structure(ids, stats)) if k in TEXTE_PROBLEME]
    if absentes:
        notes.append("ne figure(nt) pas dans ton profil : " + ", ".join(nom_fr(stats[i]["name"]) if i in stats else f"carte {i}" for i in absentes))
    non_poss = formes_non_possedees(ids, slots, profil)
    if non_poss:
        notes.append("tu joues en évolution " + ", ".join(nom_fr(stats[i]["name"]) if i in stats else str(i) for i in non_poss) + " mais ton profil indique que tu ne l'as pas")
    notes_syn = lignes_synergie(ids, _SYN["data"], mode, lambda i: nom_carte(i, False), formes_moi)
    if notes_syn:
        sections.append("**🔗 Synergies**\n" + "\n".join(notes_syn))
    if notes:
        sections.append("**⚠️ Points d'attention**\n" + "\n".join(f"• {n.capitalize()}" for n in notes))
    ctx.sections = sections


def _partie_ameliorations(ctx):
    """Changements de cartes proposés, ou meilleure version (évolutions / héros) du même deck."""
    bloc, changements, el_avant, evo_de, evo_ids, ids, mode, nom_carte, nouveau, profil, score, score_apres, sections, slots_pour, stats, tt = ctx.bloc, ctx.changements, ctx.el_avant, ctx.evo_de, ctx.evo_ids, ctx.ids, ctx.mode, ctx.nom_carte, ctx.nouveau, ctx.profil, ctx.score, ctx.score_apres, ctx.sections, ctx.slots_pour, ctx.stats, ctx.tt
    if changements:
        lig = []
        sl_am = slots_pour(nouveau)
        for sortant, entrant in changements:
            lig.append(f"🔁 {nom_carte(sortant)}{' (évolution retirée)' if sortant in evo_ids else ''} → **{nom_carte(entrant)}{ {1: ' (Evo)', 2: ' (Héros)'}.get(sl_am.get(entrant, 0), '') }**")
        el_apres = elixir_moyen(nouveau, stats, profil)
        lien_am, ligne_am = version_et_lien(nouveau, mode, profil, stats, {c: v for c, v in evo_de.items() if c in nouveau}, tt)
        syn_am = lignes_synergie(nouveau, _SYN["data"], mode, lambda i: nom_carte(i, False), formes_de(sl_am))
        bloc("🔧 Améliorations proposées", "\n".join(lig)
             + f"\n📊 estimé `≈{100 * score:.1f}%` → `≈{100 * score_apres:.1f}%`"
             + f"\n💧 élixir `{el_avant:.1f}` → `{el_apres:.1f}`"
             + ("\n🔗 **Synergies**\n" + "\n".join(syn_am) if syn_am else "")
             + (f"\n{ligne_am}" if ligne_am else "")
             + f"\n[📥 Copier le deck amélioré]({lien_am})"
             + ("" if profil else "\n-# Sans ton tag, je ne peux pas vérifier que tu possèdes ces cartes ni leur niveau."), nouveau, 3066993)
    else:
        sections.append(f"**🔧 Améliorations** : rien de mieux à proposer{' avec tes cartes' if profil else ''} (💧 élixir `{el_avant:.1f}`).")
        if mode in ("classe", "voie"):
            mv = meilleure_version(ids, evo_de, profil, stats, mode)
            actuel_evo = {c for c, v in evo_de.items() if v == 1}
            actuel_hero = {c for c, v in evo_de.items() if v == 2}
            if mv["donnees"] and (set(mv["evo"]) != actuel_evo or set(mv["hero"]) != actuel_hero):
                lien_v, ligne_v = version_et_lien(ids, mode, profil, stats, evo_de, tt)
                sections.append(f"**✨ Meilleure version de ton deck**\nMême cartes, autres emplacements : {ligne_v.replace('✨ Meilleure version : ', '')}"
                                f"\n[📥 Copier ce deck]({lien_v})")


def _partie_decks_des_meilleurs(ctx):
    """Deck le plus proche chez les meilleurs joueurs et meilleur deck jouable avec tes cartes."""
    avec_forme, bloc, details, evo_de, evo_ids, ids, mode, nom_carte, profil, slots_pour, stats, tt = ctx.avec_forme, ctx.bloc, ctx.details, ctx.evo_de, ctx.evo_ids, ctx.ids, ctx.mode, ctx.nom_carte, ctx.profil, ctx.slots_pour, ctx.stats, ctx.tt
    if mode in ("classe", "voie"):
        proche, mon = deck_proche(ids, mode, profil, evo_ids)
        if proche:
            lui = set(proche["cartes"])
            sortent = [nom_carte(i, False) for i in ids if i not in lui]
            sl_p = slots_pour(proche["cartes"])
            entrent = [avec_forme(i, sl_p) for i in proche["cartes"] if i not in set(ids)]
            slots_p = [evo_de.get(i, 0) for i in proche["cartes"]]
            txt = (f"Le deck des meilleurs joueurs le plus proche du tien : `{100 * proche['w'] / proche['g']:.1f}%` de victoires "
                   f"sur {proche['g']} parties ({proche['communes']} cartes en commun)\n🔁 {', '.join(sortent)} → **{', '.join(entrent)}**")
            if proche["perdues"]:
                txt += "\n⚠️ Retire ton évolution : " + ", ".join(nom_carte(i, False) for i in proche["perdues"])
            if proche["manquantes"]:
                txt += "\n⚠️ Il te manque ou tu as trop bas : " + ", ".join(nom_carte(i, False) for i in proche["manquantes"])
            lien_p, ligne_p = version_et_lien(proche["cartes"], mode, profil, stats, evo_de, tt)
            txt += "\n" + "\n".join(details(proche["cartes"]))
            txt += (f"\n{ligne_p}" if ligne_p else "") + f"\n[📥 Copier ce deck]({lien_p})"
            bloc("🏅 Deck proche chez les meilleurs joueurs", txt, proche["cartes"])
        top = meilleur_deck_jouable(mode, profil, proche, evo_ids, stats)
        if top:
            lien_top, ligne_top = version_et_lien(top["cartes"], mode, profil, stats, evo_de, tt)
            bloc("🏆 Le mieux classé que tu peux jouer",
                 f"`{100 * top['w'] / top['g']:.1f}%` de victoires sur {top['g']} parties\n"
                 + ", ".join(avec_forme(i, slots_pour(top["cartes"])) for i in top["cartes"])
                 + ("\n⚠️ Retire ton évolution : " + ", ".join(nom_carte(i, False) for i in top["perdues"]) if top["perdues"] else "")
                 + "\n" + "\n".join(details(top["cartes"]))
                 + (f"\n{ligne_top}" if ligne_top else "") + f"\n[📥 Copier ce deck]({lien_top})", top["cartes"])


def _partie_bien_monte(ctx):
    """Deck inspiré des meilleurs, avec les cartes que tu as au niveau 15-16."""
    avec_forme, bloc, details, evo_de, evo_ids, ids, mode, nom_carte, p0, profil, score, slots_pour, stats, tt = ctx.avec_forme, ctx.bloc, ctx.details, ctx.evo_de, ctx.evo_ids, ctx.ids, ctx.mode, ctx.nom_carte, ctx.p0, ctx.profil, ctx.score, ctx.slots_pour, ctx.stats, ctx.tt
    if mode in ("classe", "voie") and profil:
        bm = deck_bien_monte(mode, profil, stats, p0, evo_ids)
        if bm and set(bm["cartes"]) != set(ids) and bm["note"] >= score - 0.003:
            lig = [f"Inspiré d'un deck à `{100 * bm['w'] / bm['g']:.1f}%` de victoires chez les meilleurs ({bm['g']} parties) ; "
                   "la version ci-dessous est modifiée (cartes que tu as au niveau 15-16), donc son estimation est la mienne, pas ce chiffre"]
            lui, moi = set(bm["cartes"]), set(ids)
            sortent = [nom_carte(i, False) for i in ids if i not in lui]
            sl_b = slots_pour(bm["cartes"])
            entrent = [avec_forme(i, sl_b) for i in bm["cartes"] if i not in moi]
            lig.append(f"🔁 {', '.join(sortent)} → **{', '.join(entrent)}**")
            if bm["perdues"]:
                lig.append("⚠️ Retire ton évolution : " + ", ".join(nom_carte(i, False) for i in bm["perdues"]))
            lig.append(f"📊 estimé `≈{100 * (bm['note'] + EVO_PERTE * len(bm['perdues'])):.1f}%` (ton deck : `≈{100 * score:.1f}%`)"
                       + (f" · l'évolution retirée compte pour −{100 * EVO_PERTE * len(bm['perdues']):.0f} pt dans la comparaison" if bm["perdues"] else ""))
            lig += details(bm["cartes"], avec_estime=False)
            lien_b, ligne_b = version_et_lien(bm["cartes"], mode, profil, stats, evo_de, tt)
            if ligne_b:
                lig.append(ligne_b)
            lig.append(f"[📥 Copier ce deck]({lien_b})")
            bloc("💪 Version bien montée", "\n".join(lig), bm["cartes"])


def _partie_affrontements(ctx):
    """Résultats du type de deck face aux autres types (meilleur et pire affrontement)."""
    ids, mode, sections, stats = ctx.ids, ctx.mode, ctx.sections, ctx.stats
    if mode in ("classe", "voie"):
        arch = archetype([(stats[i]["name"], stats[i].get("elixir")) for i in ids if i in stats])
        duels = affrontements(arch, mode) if arch != "Autre" else []
        if len(duels) >= 2:
            meilleur, pire = max(duels, key=lambda x: x[1]), min(duels, key=lambda x: x[1])
            if meilleur[0] != pire[0]:
                txt = (f"Les decks de type **{nom_fr(arch)}** gagnent `{100 * meilleur[1]:.0f}%` contre **{nom_fr(meilleur[0])}** "
                       f"et `{100 * pire[1]:.0f}%` contre **{nom_fr(pire[0])}**")
                if pire[1] <= 0.47:
                    txt += f"\n⚠️ Prépare une réponse aux decks {nom_fr(pire[0])}."
                sections.append("**⚔️ Affrontements**\n" + txt)


def _partie_fin(ctx):
    """Cartes à monter, autres decks de guerre, et note de lecture."""
    autres, decks, ids, mode, nom_carte, profil, sections = ctx.autres, ctx.decks, ctx.ids, ctx.mode, ctx.nom_carte, ctx.profil, ctx.sections
    if profil:
        faibles = sorted((niveau_jeu(profil[i]), i) for i in ids if i in profil and manque(profil[i]) >= NIVEAUX_MANQUANTS_ALERTE)
        if faibles:
            sections.append("**⬆️ À monter en priorité** : " + ", ".join(nom_carte(i) for _, i in faibles[:3])
                            + "\n-# Une carte très en dessous du niveau max pèse plus qu'un changement de carte.")
    if mode == "gdc":
        if autres:
            sections.append("**🛡️ Tes autres decks de guerre** (retrouvés dans ton historique, je n'utilise aucune de leurs cartes)\n"
                            + "\n".join(f"Deck {chr(66 + k)} : " + ", ".join(nom_carte(i, False) for i in a) for k, a in enumerate(autres)))
        if len(autres) < 3:
            sections.append(f"-# 💡 Je n'ai retrouvé que {len(autres)} autre{'s' if len(autres) > 1 else ''} deck{'s' if len(autres) > 1 else ''} de guerre dans ton historique "
                            "(l'API ne garde que tes 25 derniers combats). Pour être sûr qu'aucune carte n'est en commun, colle tes 4 decks dans le même message.")
    elif len(decks) > 1:
        sections.append("-# Plusieurs decks collés : seul le premier est analysé dans ce mode.")
    sections.append("-# Estimation basée sur le winrate des cartes chez les meilleurs joueurs, niveau des cartes pris en compte : "
                    "un conseil, pas une garantie. Je juge les cartes une par une, pas ta façon de jouer : si ton deck marche déjà bien, garde-le et monte tes cartes.")


def _assembler_embed(ctx):
    """Assemble l'embed principal (taille limitée par Discord) et range les images des decks."""
    blocs, evo_de, ids, images, nom_mode, profil, sections, stats, titres_images = ctx.blocs, ctx.evo_de, ctx.ids, ctx.images, ctx.nom_mode, ctx.profil, ctx.sections, ctx.stats, ctx.titres_images
    pied = {"text": "Autre deck ? Colle le lien (écris gdc, voie ou classe avant) · !aide pour les consignes"}
    titre_principal = f"🔎 Analyse de deck — {nom_mode}"
    # Discord limite un message à 6000 caractères de texte au total, tous embeds confondus : l'embed principal prend le reste
    reste = 5800 - sum(len(e["title"]) + len(e.get("description", "")) for e in blocs) - len(titre_principal) - len(pied["text"]) - 60
    embed = {"title": titre_principal, "description": assembler(sections, max(1200, min(4000, reste))), "color": 3447003, "footer": pied}
    if images is not None:
        avant = embed_image_deck(images, "deck.png", "🃏 Ton deck", ids, {c: v for c, v in evo_de.items() if not est_champion(c, stats, profil)}, profil) if titres_images is None else None
        embed["_avant"] = [avant] if avant else []
        embed["_apres"] = blocs
        if blocs:                                # le pied de page va sur le dernier embed
            blocs[-1]["footer"] = embed.pop("footer")
    return embed


def construire_reponse(mode, decks, tag, devine, images=None, titres_images=None):
    """Renvoie (texte_simple, embed). Si `images` est un dict, on y range les images des decks {nom: octets} et l'embed
    porte en plus les clés "_avant" / "_apres" (listes d'embeds-images à placer avant / après lui, à retirer avant l'envoi)."""
    note_auto = None
    if not decks:
        decks, note_auto = decks_du_joueur(mode, tag)
    ids, slots, tt = decks[0]
    nom_mode = MODES[mode]["nom"]
    data, source = donnees_du_mode(mode)
    if data is None:
        return (f"Je n'arrive pas à récupérer les meilleurs joueurs du mode **{nom_mode}** pour le moment. "
                "Réessaie un peu plus tard.", None)
    stats, p0, combats = stats_cartes(data)
    if combats < MIN_COMBATS_MODE:
        precision = (" Les combats de guerre ne restent que peu de temps dans l'historique des joueurs : "
                     "réessaie pendant la guerre (du jeudi au lundi)." if mode == "gdc" else "")
        return (f"Je n'ai trouvé que {combats} combats récents pour le mode **{nom_mode}** "
                f"(il m'en faut au moins {MIN_COMBATS_MODE}).{precision}", None)

    definir_synergies(mode)
    profil = None
    if tag:
        p = api_get(f"/players/{enc(tag)}")
        if p and p.get("cards"):
            profil = {c["id"]: c for c in p["cards"]}
    autres = []
    if mode == "gdc" and tag:
        autres = autres_decks_guerre(tag, [d[0] for d in decks], 4 - len(decks))
    if mode == "gdc" and len(decks) >= 2:
        return None, construire_embed_gdc(decks, autres, stats, p0, combats, profil, source, note_auto, images)
    exclues = {c for a in autres for c in a}
    evo = [s > 0 for s in slots]

    absentes = [i for i in ids if profil and i not in profil]
    score = note_deck(ids, stats, p0, profil)
    deck_complet = stats_deck_complet(ids, mode)
    formes_moi = formes_de({i: slots[p] for p, i in enumerate(ids) if not est_champion(i, stats, profil)})
    deck_forme = forme_deck_observee(ids, formes_moi, mode)
    el_avant = elixir_moyen(ids, stats, profil)
    evo_de = {i: slots[p] for p, i in enumerate(ids)}
    evo_ids = {i for i, v in evo_de.items() if v}          # tes évolutions : retirées seulement si le deck est nettement mieux sans
    deck_connu = bool(deck_complet and deck_complet.get("type") == "exact" and deck_complet["g"] >= MIN_PARTIES_DECK_CONNU)
    nouveau, changements = ameliorer(ids, evo, stats, p0, profil, exclues, deck_connu)
    score_apres = note_deck(nouveau, stats, p0, profil)

    r = _Redaction(mode, stats, p0, profil, evo_de, images, titres_images)
    nom_carte, slots_pour, avec_forme, bloc, details = r.nom_carte, r.slots_pour, r.avec_forme, r.bloc, r.details
    blocs, sections = r.blocs, r.sections
    ctx = SimpleNamespace(absentes=absentes, autres=autres, avec_forme=avec_forme, bloc=bloc, blocs=blocs, changements=changements, combats=combats, data=data, deck_complet=deck_complet, deck_forme=deck_forme, decks=decks, details=details, devine=devine, el_avant=el_avant, evo=evo, evo_de=evo_de, evo_ids=evo_ids, formes_moi=formes_moi, ids=ids, images=images, mode=mode, nom_carte=nom_carte, nom_mode=nom_mode, note_auto=note_auto, nouveau=nouveau, p0=p0, profil=profil, score=score, score_apres=score_apres, sections=sections, slots=slots, slots_pour=slots_pour, source=source, stats=stats, titres_images=titres_images, tt=tt)
    _partie_tes_cartes(ctx)
    _partie_ameliorations(ctx)
    _partie_decks_des_meilleurs(ctx)
    _partie_bien_monte(ctx)
    _partie_affrontements(ctx)
    _partie_fin(ctx)
    return None, _assembler_embed(ctx)


def construire_embed_gdc(decks, autres, stats, p0, combats, profil, source, note_auto=None, images=None):
    """Analyse de plusieurs decks de guerre à la fois, sans carte commune.
    `autres` : decks retrouvés dans l'historique du joueur, qui ne sont pas modifiés (seules leurs cartes sont protégées)."""
    nb = len(decks)
    ids_liste = [d[0] for d in decks] + list(autres)
    evos = [[s > 0 for s in d[1]] for d in decks] + [[False] * 8 for _ in autres]
    tous = [c for ids in ids_liste for c in ids]
    doublons = sorted({c for c in tous if tous.count(c) > 1})
    tous_nouveaux, changements = optimiser_ensemble(ids_liste, evos, stats, p0, profil, nb_modifiables=nb)
    nouveaux = tous_nouveaux[:nb]
    ids_liste_modif = ids_liste[:nb]
    avant = sum(note_deck(i, stats, p0, profil) for i in ids_liste_modif) / nb
    apres = sum(note_deck(i, stats, p0, profil) for i in nouveaux) / nb

    def nom(i):
        n = nom_fr(stats[i]["name"]) if i in stats else f"carte {i}"
        if profil and i in profil:
            n += f" (niv. {niveau_jeu(profil[i])}/16)"
        return n

    entete = (f"**{etiquette(avant, p0)}** · moyenne estimée de tes {nb} decks `≈{100 * avant:.1f}%` → "
              f"`≈{100 * apres:.1f}%` (moyenne du mode : `{100 * p0:.1f}%`)\n"
              f"-# {combats} combats analysés · Guerre de clan" + (" · données lues en direct" if source == "direct" else ""))
    if note_auto:
        entete += f"\n-# {note_auto}"
    if doublons:
        entete += ("\n⚠️ Cartes présentes dans plusieurs decks : " + ", ".join(nom_fr(stats[c]["name"]) if c in stats else str(c) for c in doublons)
                   + " (corrigé ci-dessous)")
    sections = [entete]
    embeds_images = []
    for k, deck in enumerate(nouveaux):
        slots = [decks[k][1][p] if deck[p] == ids_liste[k][p] else 0 for p in range(8)]
        if images is not None:
            e_img = embed_image_deck(images, f"deck{k + 1}.png", f"🃏 Deck {k + 1}", deck, dict(zip(deck, slots)), profil)
            if e_img:
                embeds_images.append(e_img)
        lignes = []
        for kk, sortant, entrant, origine in changements:
            if kk != k:
                continue
            lignes.append(f"🔁 {nom(sortant)} → **{nom(entrant)}**")
        el_av = elixir_moyen(ids_liste[k], stats, profil)
        el_ap = elixir_moyen(deck, stats, profil)
        note_av, note_ap = note_deck(ids_liste[k], stats, p0, profil), note_deck(deck, stats, p0, profil)
        bloc = f"**Deck {k + 1}** · `≈{100 * note_av:.1f}%` → `≈{100 * note_ap:.1f}%` · 💧 `{el_av:.1f}` → `{el_ap:.1f}`\n"
        bloc += "\n".join(lignes) if lignes else "✅ inchangé"
        bloc += f"\n[📥 Copier le deck {k + 1}]({lien_deck_ordonne(deck, slots, decks[k][2], stats, profil)})"
        sections.append(bloc)
    if autres:
        sections.append("**🛡️ Decks retrouvés dans ton historique** (non modifiés)\n"
                        + "\n".join(f"Deck {nb + k + 1} : " + ", ".join(nom_fr(stats[i]["name"]) if i in stats else str(i) for i in a) for k, a in enumerate(autres)))
    toutes = [c for d in tous_nouveaux for c in d]
    sections.append(f"-# Les {len(tous_nouveaux)} decks n'ont aucune carte en commun ({len(set(toutes))} cartes différentes). "
                    "Estimation basée sur le winrate des cartes chez les meilleurs joueurs, niveau des cartes pris en compte : un conseil, pas une garantie."
                    + ("" if profil else " Sans ton tag, je ne peux pas vérifier que tu possèdes ces cartes ni leur niveau."))
    embed = {"title": "🔎 Analyse de tes decks de guerre", "description": assembler(sections), "color": 3447003,
             "footer": {"text": "Autre analyse ? Colle tes 4 liens (écris gdc avant) · !aide pour les consignes"}}
    if images is not None:
        embed["_avant"] = embeds_images
        embed["_apres"] = []
    return embed


# ========================
# 🔹 Discord (bot)
# ========================
def discord(methode, chemin, **kw):
    """Appel à l'API Discord. Renvoie (code, json) ; réessaie en cas de limite de débit, et en cas de panne passagère de Discord
    (erreur 5xx) pour les lectures et les actions qu'on peut refaire sans risque (pas les envois de message : risque de doublon)."""
    entetes = {"Authorization": f"Bot {BOT_TOKEN}", "User-Agent": "DiscordBot (clash-deck-bot, 1.0)"}
    for essai in range(4):
        try:
            r = requests.request(methode, f"{DISCORD_API}{chemin}", headers=entetes, timeout=15, **kw)
        except requests.RequestException as e:
            print(f"[Discord réseau] {e}", file=sys.stderr)
            time.sleep(2)
            continue
        if r.status_code == 429:
            try:
                attente = float(r.json().get("retry_after", 2))
            except ValueError:
                attente = 2
            time.sleep(attente + 0.5)
            continue
        if r.status_code >= 500 and methode != "POST" and essai < 3:
            print(f"[Discord] erreur {r.status_code} de Discord, nouvel essai dans {3 * (essai + 1)} s", file=sys.stderr)
            time.sleep(3 * (essai + 1))
            continue
        try:
            corps = r.json() if r.text else None
        except ValueError:
            corps = None
        return r.status_code, corps
    return 0, None


COCHE = "%E2%9C%85"   # ✅


def envoyer_reponse(corps, pieces):
    """Poste la réponse, images jointes. Si Discord refuse le message avec les images, on réessaie sans elles."""
    chemin = f"/channels/{CHANNEL_ID}/messages"
    if pieces:
        fichiers = {f"files[{k}]": (nom, octets, "image/png") for k, (nom, octets) in enumerate(pieces.items())}
        code, rep_ = discord("POST", chemin, data={"payload_json": json.dumps(corps)}, files=fichiers)
        if code in (200, 201):
            return code, rep_
        print(f"[Image] message avec images refusé (code {code}) : {str(rep_)[:300]} -> nouvel essai sans images. "
              "(Code 403 = le bot n'a pas la permission « Joindre des fichiers » dans le salon.)", file=sys.stderr)
        sans = dict(corps)
        sans["embeds"] = [{k: v for k, v in e.items() if k != "image"} for e in corps.get("embeds", []) if e.get("description")]
        corps = sans
    return discord("POST", chemin, json=corps)


def repondre():
    manquants = [n for n, v in (("DISCORD_BOT_TOKEN", BOT_TOKEN), ("DISCORD_CHANNEL_ID", CHANNEL_ID), ("CR_API_KEY", API_KEY)) if not v]
    if manquants:
        print(f"[ERREUR] Variable(s) manquante(s) : {', '.join(manquants)}", file=sys.stderr)
        sys.exit(1)
    code, moi = discord("GET", "/users/@me")
    if code == 0 or code >= 500:
        print(f"[ATTENTION] Discord ne répond pas (code {code}) : panne passagère, nouvel essai au prochain passage (5 min).", file=sys.stderr)
        return
    if code != 200 or not moi:
        print(f"[ERREUR] Jeton du bot refusé par Discord (code {code}).", file=sys.stderr)
        sys.exit(1)
    code, messages = discord("GET", f"/channels/{CHANNEL_ID}/messages?limit=50")
    if code == 0 or code >= 500:
        print(f"[ATTENTION] Discord ne répond pas (code {code}) : panne passagère, nouvel essai au prochain passage (5 min).", file=sys.stderr)
        return
    if code != 200 or messages is None:
        print(f"[ERREUR] Impossible de lire le salon (code {code}) : le bot a-t-il accès au salon et à l'historique ?", file=sys.stderr)
        sys.exit(1)

    maintenant = maintenant_utc()
    if messages and all(not m.get("content") for m in messages if not (m.get("author") or {}).get("bot")) \
            and any(not (m.get("author") or {}).get("bot") for m in messages):
        print("[ATTENTION] Les messages sont vides : active « Message Content Intent » dans le portail développeur Discord.",
              file=sys.stderr)

    traites = 0
    for m in sorted(messages, key=lambda x: int(x["id"])):
        auteur = m.get("author") or {}
        if auteur.get("bot") or auteur.get("id") == moi.get("id"):
            continue
        if any(r.get("me") for r in m.get("reactions") or []):
            continue
        contenu = (m.get("content") or "").strip()
        texte = sans_accents(contenu)
        if texte.startswith(("!aide", "!help")):
            if traites >= MAX_DEMANDES_PAR_PASSAGE:
                break
            traites += 1
            code, _ = discord("PUT", f"/channels/{CHANNEL_ID}/messages/{m['id']}/reactions/{COCHE}/@me")
            if code in (200, 204):
                code, _ = discord("POST", f"/channels/{CHANNEL_ID}/messages",
                                  json={"content": CONSIGNES, "message_reference": {"message_id": m["id"], "fail_if_not_exists": False},
                                        "allowed_mentions": {"parse": [], "replied_user": False}})
                if code not in (200, 201):
                    discord("DELETE", f"/channels/{CHANNEL_ID}/messages/{m['id']}/reactions/{COCHE}/@me")
            continue
        # Une demande : soit « !deck ... », soit directement un lien « Copier le deck » du jeu collé dans le salon
        if not (texte.startswith("!deck") or re.search(r"copydeck\?deck=[\d;]+", texte)
                or re.fullmatch(r"(?:[a-z]+\s+)?#[0-9a-z]{3,15}", texte)):
            continue
        try:
            age = (maintenant - datetime.datetime.fromisoformat(m["timestamp"])).total_seconds() / 3600
        except (KeyError, ValueError):
            age = 0
        if age > AGE_MAX_DEMANDE_H:
            continue
        if traites >= MAX_DEMANDES_PAR_PASSAGE:
            break
        traites += 1

        # On marque d'abord la demande comme prise en charge (évite les doublons en cas de problème)
        code, _ = discord("PUT", f"/channels/{CHANNEL_ID}/messages/{m['id']}/reactions/{COCHE}/@me")
        if code not in (200, 204):
            print(f"[ERREUR] Impossible d'ajouter une réaction (code {code}) : donne au bot la permission « Ajouter des réactions ».", file=sys.stderr)
            continue
        corps = {"message_reference": {"message_id": m["id"], "fail_if_not_exists": False},
                 "allowed_mentions": {"parse": [], "replied_user": False}}
        try:
            pieces = {}
            texte, embed = construire_reponse(*lire_demande(contenu), images=pieces)
            if embed:
                avant, apres = embed.pop("_avant", []), embed.pop("_apres", [])
                corps["embeds"] = avant + [embed] + apres
            else:
                corps["content"] = texte
        except ValueError as e:
            corps["content"] = str(e)
            pieces = {}
        code, _ = envoyer_reponse(corps, pieces)
        if code not in (200, 201):
            print(f"[ERREUR] Réponse non envoyée (code {code}).", file=sys.stderr)
            discord("DELETE", f"/channels/{CHANNEL_ID}/messages/{m['id']}/reactions/{COCHE}/@me")  # on réessaiera
            continue
        print(f"Demande {m['id']} traitée.")
    if not traites:
        print("Aucune nouvelle demande.")


# ========================
# 🔹 Programme principal
# ========================
def main(argv):
    mode = argv[1] if len(argv) > 1 else ""
    if mode == "repondre":
        repondre()
    elif mode == "collect":
        collecte_tous_modes()
    elif mode == "synergies":
        commande_synergies()
    else:
        print("[ERREUR] Mode inconnu. Utilise : repondre, collect ou synergies.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv)