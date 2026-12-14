"""Image des 8 cartes d'un deck (8 sur une ligne), avec coût en élixir et, si connu, niveau de la carte.

Module partagé par DeckBot.py (bot d'analyse de deck, Coach) et meta_decks.py (Top 5 des decks).
Il ne plante jamais : si une image de carte ne se télécharge pas, `bande()` renvoie None et
l'appelant garde son affichage en texte.

Les images viennent du catalogue officiel (`GET /cards`) : champs iconUrls.medium,
evolutionMedium (carte évoluée) et heroMedium (carte héros).

Dépendance : Pillow (pip install pillow).
"""
import io
import os
import sys
import time
import requests
from concurrent.futures import ThreadPoolExecutor

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:                       # Pillow absent : pas d'image, le reste du bot continue
    Image = None

LARGEUR_CARTE = 130                      # largeur d'une carte dans l'image finale (px)
HAUT_CARTE = 156
MARGE = 4
ECART = 6
HAUT_BADGE = 40                          # place sous la carte pour le niveau
LARGEUR_MOYENNE = 0                      # place à droite pour la goutte « élixir moyen »
COLONNES = 8                             # 8 cartes sur une seule ligne

_CATALOGUE = {}                          # id -> {"name", "elixir", "icon", "evo", "hero"}
_IMAGES = {}                             # url -> octets (cache du passage)
_POLICES = {}

_CHEMINS_POLICES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "DejaVuSans-Bold.ttf",
]


def _police(taille):
    if taille in _POLICES:
        return _POLICES[taille]
    police = None
    for chemin in _CHEMINS_POLICES:
        try:
            police = ImageFont.truetype(chemin, taille)
            break
        except OSError:
            continue
    if police is None:
        try:
            police = ImageFont.load_default(taille)
        except TypeError:                 # très vieux Pillow
            police = ImageFont.load_default()
    _POLICES[taille] = police
    return police


# ========================
# 🔹 Catalogue et téléchargement
# ========================
def charger_catalogue(api_get):
    """Remplit le catalogue des cartes (un seul appel à l'API, mis en cache). `api_get(path)` renvoie le JSON ou None."""
    if _CATALOGUE:
        return _CATALOGUE
    data = api_get("/cards") or {}
    for c in data.get("items") or []:
        urls = c.get("iconUrls") or {}
        if c.get("id") is None or not urls.get("medium"):
            continue
        _CATALOGUE[c["id"]] = {
            "name": c.get("name", "?"), "elixir": c.get("elixirCost"),
            "icon": urls.get("medium"), "evo": urls.get("evolutionMedium"), "hero": urls.get("heroMedium"),
        }
    if not _CATALOGUE:
        print("[Image] catalogue des cartes indisponible : pas d'image de deck.", file=sys.stderr)
    return _CATALOGUE


def _telecharger(url):
    if url in _IMAGES:
        return _IMAGES[url]
    octets = None
    for essai in range(3):
        try:
            r = requests.get(url, timeout=15)
            if r.status_code == 200 and r.content:
                octets = r.content
                break
        except requests.RequestException as e:
            print(f"[Image] {url} : {e}", file=sys.stderr)
        time.sleep(1 + essai)
    _IMAGES[url] = octets
    return octets


def _ouvrir(url):
    octets = _telecharger(url) if url else None
    if not octets:
        return None
    try:
        return Image.open(io.BytesIO(octets)).convert("RGBA")
    except Exception as e:                # image corrompue
        print(f"[Image] image illisible ({url}) : {e}", file=sys.stderr)
        return None


# ========================
# 🔹 Dessin
# ========================
def _goutte(dessin, x, y, r, texte):  # noqa
    """Goutte d'élixir rose avec le coût dedans, centrée en (x, y)."""
    dessin.polygon([(x, y - r * 1.75), (x - r * 0.92, y - r * 0.35), (x + r * 0.92, y - r * 0.35)], fill=(214, 38, 190, 255))
    dessin.ellipse([x - r, y - r, x + r, y + r], fill=(214, 38, 190, 255), outline=(255, 255, 255, 255), width=2)
    police = _police(int(r * (1.3 if len(str(texte)) <= 1 else 0.95)))
    dessin.text((x, y + 1), str(texte), font=police, fill=(255, 255, 255, 255), anchor="mm",
                stroke_width=1, stroke_fill=(90, 10, 80, 255))


def _badge_niveau(dessin, cx, y, niveau, largeur=114, haut=34):
    """Pastille « Niv. N » centrée en cx ; dorée au niveau max (16)."""
    maxi = niveau >= 16
    fond = (60, 46, 8, 255) if maxi else (28, 31, 40, 255)
    bord = (255, 196, 40, 255) if maxi else (110, 118, 140, 255)
    couleur = (255, 214, 80, 255) if maxi else (255, 255, 255, 255)
    dessin.rounded_rectangle([cx - largeur // 2, y, cx + largeur // 2, y + haut], radius=haut // 2, fill=fond, outline=bord, width=2)
    dessin.text((cx, y + haut // 2 + 1), f"Niv.{niveau}", font=_police(23), fill=couleur, anchor="mm")


def _marque_forme(dessin, x, y, forme):
    """Petit repère quand l'image évolution / héros n'est pas disponible."""
    texte = {"e": "EVO", "h": "HÉROS"}.get(forme)
    if not texte:
        return
    police = _police(15)
    l = int(dessin.textlength(texte, font=police)) + 16
    couleur = (150, 60, 220, 255) if forme == "e" else (230, 150, 20, 255)
    dessin.rounded_rectangle([x, y, x + l, y + 22], radius=6, fill=couleur)
    dessin.text((x + l // 2, y + 12), texte, font=police, fill=(255, 255, 255, 255), anchor="mm")


def elixir_moyen(ids):
    """Coût moyen en élixir des cartes (d'après le catalogue), ou None s'il manque des coûts."""
    couts = [(_CATALOGUE.get(i) or {}).get("elixir") for i in ids]
    couts = [c for c in couts if c]
    return sum(couts) / len(couts) if len(couts) >= max(1, len(ids) - 1) else None


def bande(cartes, avec_niveau=False, avec_moyenne=False):
    """Image PNG (octets) des cartes d'un deck, sur une seule ligne de 8, ou None si une image manque.

    cartes : liste de dicts {"id": int, "forme": 'n'|'e'|'h', "niveau": int|None}.
    Les cartes sont dessinées dans l'ordre donné, 4 par rangée. Fond transparent."""
    if Image is None:
        print("[Image] Pillow n'est pas installé (ajoute « pip install pillow » dans le workflow) : pas d'image.", file=sys.stderr)
        return None
    if not _CATALOGUE or not cartes:
        print("[Image] catalogue des cartes vide : pas d'image.", file=sys.stderr)
        return None

    # Téléchargements en parallèle (le cache évite les doublons entre decks)
    voulues = []
    for c in cartes:
        info = _CATALOGUE.get(c["id"])
        if not info:
            print(f"[Image] carte {c['id']} absente du catalogue : pas d'image.", file=sys.stderr)
            return None
        url, utilisee = info["icon"], "n"
        if c.get("forme") == "e" and info.get("evo"):
            url, utilisee = info["evo"], "e"
        elif c.get("forme") == "h" and info.get("hero"):
            url, utilisee = info["hero"], "h"
        voulues.append((url, utilisee))
    with ThreadPoolExecutor(max_workers=8) as ex:
        images = list(ex.map(lambda v: _ouvrir(v[0]), voulues))
    # image d'évolution ou de héros indisponible : on prend l'image normale de la carte (la forme est alors écrite à côté)
    for k, (im, (url, utilisee)) in enumerate(zip(images, voulues)):
        if im is None and utilisee != "n":
            normale = _CATALOGUE[cartes[k]["id"]]["icon"]
            print(f"[Image] image {'héros' if utilisee == 'h' else 'évolution'} de la carte {cartes[k]['id']} indisponible : image normale.", file=sys.stderr)
            images[k] = _ouvrir(normale)
            voulues[k] = (normale, "n")
    if any(im is None for im in images):
        print("[Image] téléchargement d'une carte impossible : pas d'image.", file=sys.stderr)
        return None

    lignes = (len(cartes) + COLONNES - 1) // COLONNES
    haut_ligne = HAUT_CARTE + (HAUT_BADGE if avec_niveau else 0)
    largeur = 2 * MARGE + COLONNES * LARGEUR_CARTE + (COLONNES - 1) * ECART + (118 if avec_moyenne else 0)
    hauteur = 2 * MARGE + lignes * haut_ligne + (lignes - 1) * ECART
    toile = Image.new("RGBA", (largeur, hauteur), (0, 0, 0, 0))
    dessin = ImageDraw.Draw(toile)

    for k, (c, im, (_, utilisee)) in enumerate(zip(cartes, images, voulues)):
        info = _CATALOGUE[c["id"]]
        rang, col = divmod(k, COLONNES)
        x = MARGE + col * (LARGEUR_CARTE + ECART)
        y = MARGE + rang * (haut_ligne + ECART)
        rapport = min(LARGEUR_CARTE / im.width, HAUT_CARTE / im.height)
        im = im.resize((max(1, round(im.width * rapport)), max(1, round(im.height * rapport))), Image.LANCZOS)
        toile.alpha_composite(im, (x + (LARGEUR_CARTE - im.width) // 2, y + (HAUT_CARTE - im.height) // 2))
        if c.get("forme") in ("e", "h") and utilisee == "n":      # pas d'image spéciale : on l'indique à côté
            _marque_forme(dessin, x + 4, y + HAUT_CARTE - 26, c["forme"])
        if info.get("elixir"):
            _goutte(dessin, x + 20, y + 30, 16, info["elixir"])
        if avec_niveau and c.get("niveau"):
            _badge_niveau(dessin, x + LARGEUR_CARTE // 2, y + HAUT_CARTE + 3, int(c["niveau"]))

    moyenne = elixir_moyen([c["id"] for c in cartes]) if avec_moyenne else None
    if moyenne is not None:                  # grande goutte rose à droite : élixir moyen du deck
        cx = largeur - MARGE - LARGEUR_MOYENNE // 2 + 6
        _goutte(dessin, cx, MARGE + HAUT_CARTE // 2 + 10, 36, f"{moyenne:.1f}")
        dessin.text((cx, MARGE + HAUT_CARTE // 2 + 62), "moy.", font=_police(20), fill=(230, 160, 225, 255), anchor="mm")

    sortie = io.BytesIO()
    toile.save(sortie, "PNG", optimize=True)
    return sortie.getvalue()