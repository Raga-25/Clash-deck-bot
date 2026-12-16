# Clash Deck Bot

Bots Discord pour Clash Royale qui tournent entièrement sur **GitHub Actions**, sans serveur ni ordinateur :

- **DeckBot** : un joueur colle son deck dans un salon, le bot répond avec une note, les points faibles et jusqu'à 2 cartes à changer.
- **Coach** : bouton « Mon coaching » épinglé dans le salon du coach ; le joueur choisit son nom (ou tape un tag avec « Autre joueur »), le bot analyse ses derniers combats et lui donne un plan d'action, visible par lui seul.
- **Constructeur de deck** (salon `🧱-deck-builder`) : un joueur choisit son nom, le mode et ses cartes à inclure / exclure dans des menus ; le bot lui propose 3 decks adaptés à ses niveaux (réponse visible par lui seul). Menus gérés par le Worker Cloudflare du dépôt `Clash-bilan`, calcul dans `Builder.py` (workflow `deck_builder.yml`).
- **Chef d'orchestre** : relance les tâches programmées que GitHub a oubliées, dans ce dépôt et dans les dépôts `Clash-bilan` et `GTA6-Encyclopedia`.

Les données viennent de l'API officielle Clash Royale, appelée via le proxy RoyaleAPI (`proxy.royaleapi.dev`).

---

## Sommaire

1. [Utilisation dans Discord](#1-utilisation-dans-discord)
2. [Contenu du dépôt](#2-contenu-du-dépôt)
3. [Workflows et horaires](#3-workflows-et-horaires)
4. [Secrets à configurer](#4-secrets-à-configurer)
5. [Fichiers de données](#5-fichiers-de-données)
6. [Comment le bot juge un deck](#6-comment-le-bot-juge-un-deck)
7. [Le Coach en détail](#7-le-coach-en-détail)
8. [Chef d'orchestre](#8-chef-dorchestre)
9. [Mises à jour, sauvegardes et restauration](#9-mises-à-jour-sauvegardes-et-restauration)
10. [Tests](#10-tests)
11. [Dépannage](#11-dépannage)

---

## 1. Utilisation dans Discord

### DeckBot (salon `#bot-decks`)

1. Dans le jeu, appuie sur **« Copier le deck »**.
2. Colle le message dans le salon, en écrivant le mode avant ou après le lien :

| Mode | Ce qu'on écrit | Alias acceptés |
|---|---|---|
| Classé (Parcours des légendes) | rien (mode par défaut) ou `classe` | `ranked`, `parcours`, `pol`, `legendes` |
| Guerre de clan | `gdc` | `guerre`, `war` |
| Voie des trophées | `voie` | `trophees`, `ladder`, `route` |

Exemples :

```
gdc https://link.clashroyale.com/fr?clashroyale://copyDeck?deck=...&slots=...&tt=...&id=TAG
!deck voie <lien>
classe #TAG          ← sans lien : le bot lit ton deck dans tes derniers combats
!aide                ← affiche les consignes
```

- Le bot met un ✅ sur la demande prise en compte et répond sous le message **en 5 à 10 minutes** (il passe toutes les 5 minutes).
- Le lien contient le tag du joueur : le bot connaît donc le **niveau de ses cartes**, ses évolutions et ses héros.
- **En guerre** : colle le ou les decks à améliorer. Le bot retrouve les autres decks de guerre du joueur grâce à son tag et n'utilise aucune de leurs cartes. Jusqu'à 4 decks par message (hors guerre, seul le premier est analysé).

La réponse contient :

- l'image des 8 cartes (coût en élixir et niveau) ;
- la note estimée du deck et le winrate de chaque carte dans le mode choisi ;
- les points faibles (défense aérienne, structure du deck…) ;
- jusqu'à **2 cartes à remplacer**, avec niveaux et élixir avant/après ;
- un **lien pour copier le deck amélioré** directement dans le jeu.

### Coach (salon dédié)

Bouton **« Mon coaching »** du message épinglé → menu des membres des clans 2 et 3 (le dernier nom choisi est retenu)
ou **« Autre joueur »** (popup pour taper un tag) → **« Analyser »**. Le Worker Cloudflare (dépôt `Clash-bilan`) lance
`coach.yml` ; la réponse arrive en 45 secondes environ, visible par le joueur seul, en plusieurs embeds :

- 🧠 **Coach de [joueur]** : bilan, bêtes noires (types de decks adverses qui te battent) ;
- 🔬 **Comment tu joues** : gestion de l'élixir, moments de la journée, effet des défaites (tilt), fatigue ;
- 📚 **Ton historique** : tendance, tes decks, tes matchups (à partir de 40 combats en mémoire) ;
- analyse de ton **deck principal**, avec le même moteur que DeckBot ;
- 🃏 **Tes cartes** : cartes fortes que tu possèdes sans les jouer, cartes à monter en priorité ;
- 🚀 **Ton plan d'action** : conseils classés par effet estimé sur tes résultats.

---

## 2. Contenu du dépôt

| Fichier | Rôle |
|---|---|
| `DeckBot.py` | Bot d'analyse de deck : lecture des demandes, collecte des stats, calcul des synergies, réponses Discord |
| `Coach.py` | Coach personnel ; réutilise le moteur de `DeckBot.py` |
| `CartesImage.py` | Image des 8 cartes d'un deck (Pillow). Facultatif : sans lui, les réponses restent en texte. Aussi utilisé par `meta_decks.py` dans `Clash-bilan` |
| `declencheur.py` | Chef d'orchestre qui rattrape les lancements programmés manqués |
| `fusion_git.py` | Résout un conflit Git sur `historique/*.json` en fusionnant les deux versions (aucun combat perdu) |
| `requirements.txt` | Dépendances : `requests`, `pillow` |
| `data_*.json`, `synergies.json` | Données collectées (voir [section 5](#5-fichiers-de-données)) |
| `historique/` | Historique permanent des combats des joueurs passés par le Coach (`TAG.json`) |
| `tests/` | Tests automatiques |
| `.github/workflows/` | Les workflows GitHub Actions |

---

## 3. Workflows et horaires

Les horaires `cron` sont en **UTC** : ajoute 1 h en hiver et 2 h en été pour l'heure de Paris. GitHub peut retarder ou sauter un lancement programmé ; le chef d'orchestre s'occupe de les rattraper.

### `deckbot.yml` · Bot analyse de deck

| Horaire (UTC) | Tâche | Commande |
|---|---|---|
| toutes les 5 min | Lire le salon et répondre | `python DeckBot.py repondre` |
| toutes les 6 h, à h20 | Enregistrer les stats des cartes et des paires chez les meilleurs joueurs | `python DeckBot.py collect` |
| lundi 5h50 | Recalculer `synergies.json` | `python DeckBot.py synergies` |
| 4h40 et 16h40 | Mettre à jour l'historique des joueurs du Coach | `python Coach.py historique` |

Lancement manuel : Actions → « Bot analyse de deck » → Run workflow → choisir le mode (`repondre`, `collect`, `synergies`, `historique`).

Après `collect`, `synergies` et `historique`, les fichiers de données sont enregistrés dans le dépôt (5 essais en cas de conflit). Si une de ces tâches échoue, une alerte part dans le salon des logs.

### `coach.yml` · Coach personnel

| Horaire (UTC) | Tâche |
|---|---|
| toutes les 10 min | `python Coach.py repondre`, puis enregistrement de `historique/` |

### Autres workflows

| Workflow | Quand | Rôle |
|---|---|---|
| `declencheur.yml` · Chef d'orchestre | appelé toutes les 10 min par le cron externe ; filet de sécurité à h07 et h37 | Rattrape les lancements manqués des 3 dépôts |
| `sauvegarde.yml` · Sauvegarde des données | dimanche 3h37 UTC | Archive tous les `.json` dans la branche `sauvegardes` (8 semaines gardées) |
| `restaurer-sauvegarde.yml` | à la main | Remet une sauvegarde en place |
| `installer-zip.yml` | à la main | Installe une mise à jour du code envoyée en zip |
| `tests.yml` | à chaque modification d'un `.py` ou de `tests/` | Lance les tests |

---

## 4. Secrets à configurer

Settings → Secrets and variables → Actions → New repository secret.

| Secret | Utilisé par | Contenu |
|---|---|---|
| `CR_API_KEY` | DeckBot, Coach | Clé de l'API Clash Royale, créée pour l'IP du proxy RoyaleAPI (`45.79.218.79`) |
| `DISCORD_BOT_TOKEN` | DeckBot, Coach | Jeton du bot Discord (Developer Portal → Bot → Reset Token). Le bot doit lire et écrire dans les deux salons, ajouter des réactions et joindre des fichiers |
| `DISCORD_CHANNEL_ID` | DeckBot | Identifiant du salon `#bot-decks` |
| `DISCORD_CHANNEL_COACH` | Coach | Identifiant du salon du Coach |
| `DISCORD_WEBHOOK_LOGS` | alertes | Webhook du salon des logs (facultatif mais conseillé) |
| `DECLENCHEUR_TOKEN` | Chef d'orchestre | Jeton GitHub *fine-grained* avec **Actions : Read and write** et **Contents : Read** sur les 3 dépôts |
| `INSTALL_TOKEN` | Installation par zip | Jeton GitHub *fine-grained* avec **Contents** et **Workflows : Read and write** sur ce dépôt (sans lui, les fichiers `.github/workflows` ne peuvent pas être mis à jour) |

> Pour avoir l'identifiant d'un salon : Discord → Réglages → Avancés → Mode développeur, puis appui long sur le salon → Copier l'identifiant.

---

## 5. Fichiers de données

Ces fichiers sont écrits par les workflows : **ne pas les modifier à la main**. L'installation par zip ne les touche jamais.

| Fichier | Contenu | Mis à jour |
|---|---|---|
| `data_gdc.json` | Stats des cartes en guerre de clan (21 derniers jours), joueurs des 60 meilleurs clans de guerre | toutes les 6 h |
| `data_classe.json` | Stats des cartes en Classé (10 derniers jours), 450 meilleurs joueurs | toutes les 6 h |
| `data_voie.json` | Stats des cartes en voie des trophées (10 derniers jours), classement + membres de clans français | toutes les 6 h |
| `data_paires.json` | Parties et victoires par paire de cartes, par mode, évolutions et héros compris | toutes les 6 h |
| `data_decks.json` | Decks complets joués et leurs résultats | toutes les 6 h |
| `synergies.json` | Synergies des paires de cartes, par mode. Aussi lu par `Analyse.py` et `Analyse3.py` dans `Clash-bilan` (secret `SYNERGIES_URL` là-bas) | chaque lundi |
| `historique/TAG.json` | Combats d'un joueur passé par le Coach : jusqu'à 300 combats, 80 joueurs au plus, effacé après 120 jours sans demande | à chaque demande et 2 fois par jour |

---

## 6. Comment le bot juge un deck

- Un mode n'est évalué qu'à partir de **300 combats** collectés. Une carte n'est jugée qu'à partir de **100 parties**, avec un lissage pour éviter les winrates extrêmes sur peu de parties.
- La note du deck part du winrate de ses cartes. Si le deck exact a été joué au moins **100 fois**, son vrai winrate entre dans la note.
- Les **synergies** comptent : une paire de cartes doit avoir au moins 150 parties (40 dans le mode) pour être prise en compte.
- Remplacements : **2 cartes au plus**, jamais une carte à plus de **3 niveaux du maximum**, et en respectant le rôle de la carte retirée (sort, bâtiment, anti-air…).
- Un changement n'est proposé que s'il rapporte assez : 0,8 point estimé pour remplacer une carte très sous-niveau, 1,5 point pour une carte bien montée. Retirer une carte en évolution coûte 1 point, donc le deck proposé doit être nettement meilleur.
- En guerre, les données ne viennent que du jeudi au lundi, et les 4 decks sont optimisés ensemble, sans carte en commun.
- Le bot peut aussi proposer un **deck proche** très joué chez les meilleurs joueurs (au moins 10 parties et 5 cartes en commun), ou le meilleur deck jouable avec tes niveaux.

C'est une **estimation**, pas une garantie : sur 37 decks joués plus de 150 fois en Classé, l'estimation à partir des cartes s'écarte en moyenne de 3,5 points du vrai winrate.

---

## 7. Le Coach en détail

- L'API ne donne que les **25 derniers combats** d'un joueur. Le Coach les range donc dans `historique/TAG.json` à chaque demande et deux fois par jour, jusqu'à 300 combats. Ces données sont publiques, d'où leur stockage dans ce dépôt public.
- Une observation n'est annoncée que si l'échantillon est assez grand : au moins 8 combats récents, 5 parties contre un même type de deck, 8 combats par tranche horaire.
- Seuils statistiques : à partir d'environ 95 % de certitude, une **tendance** est signalée ; à partir d'environ 98 %, l'observation peut entrer dans le **plan d'action**. Quand plusieurs choses sont comparées à la fois (cartes adverses, créneaux…), l'écart est corrigé pour ne pas faire ressortir un hasard.
- Les decks adverses sont classés par plan de jeu : aérien, gros tank, siège, cycle, lourd.
- Si le Coach et la mise à jour de l'historique enregistrent le même joueur en même temps, `fusion_git.py` garde les combats des deux versions.

---

## 8. Chef d'orchestre

GitHub ne lance pas toujours les workflows programmés (`schedule`). Un service de cron externe appelle donc `declencheur.yml` toutes les 10 minutes.

Pour chaque workflow des dépôts surveillés (`Clash-bilan`, `Clash-deck-bot`, `GTA6-Encyclopedia`), `declencheur.py` :

1. lit les horaires `cron:` du fichier `.yml` ;
2. cherche la dernière heure prévue ;
3. si aucun lancement n'a eu lieu depuis et que l'heure est passée de plus de **25 minutes**, déclenche le workflow à la main avec les mêmes réglages que l'horaire manqué (par exemple `collect` ou `synergies` pour DeckBot).

Garde-fous :

- un workflow qui a tourné à l'heure n'est jamais relancé ;
- un horaire manqué depuis plus de **4 h** est abandonné (2 h pour `warroom.yml` et `hall_of_fame.yml`) ;
- pour les tâches fréquentes (toutes les 5 ou 10 minutes), il vérifie seulement qu'un lancement a eu lieu récemment ;
- les workflows manuels (tests, installation, restauration…) sont ignorés.

Pour tester sans rien lancer : Actions → « Chef d'orchestre » → Run workflow → cocher **dry**.

Variables facultatives : `DECLENCHEUR_DEPOTS` (liste des dépôts, séparés par des virgules).

---

## 9. Mises à jour, sauvegardes et restauration

### Installer une mise à jour depuis l'iPhone

1. Ajoute le fichier `mise-a-jour-….zip` à la racine du dépôt (Add file → Upload files → Commit).
2. Actions → **« Installer une mise à jour (zip) »** → Run workflow.

Garanties :

- aucun fichier de données n'est copié ni supprimé (`*.json`, `data/`, `historique/`, `assets/images/`) ;
- rien n'est effacé sauf les fichiers listés dans `SUPPRIMER.txt` (jamais des données) ;
- le zip est refusé s'il ne contient pas `DeckBot.py`, c'est-à-dire s'il n'est pas celui de ce dépôt ;
- il faut exactement **un** zip à la racine ; il est supprimé après l'installation.

### Sauvegardes

Chaque dimanche, tous les `.json` sont compressés dans la branche **`sauvegardes`** (8 semaines gardées, sans historique qui grossit). Une alerte part dans le salon des logs si un fichier est illisible ou si les données ont diminué de plus de moitié depuis la semaine précédente.

### Restaurer

Actions → **« Restaurer une sauvegarde »** → Run workflow :

- **sauvegarde** : une date (`2026-12-13`) ou `derniere` ;
- **fichier** : un seul fichier (`data_paires.json`, `historique/UV88RR0YR.json`…) ou vide pour tout ;
- **confirmer** : écrire `OUI`.

L'état actuel est d'abord archivé (`avant-restauration-…`, 4 copies gardées) : une restauration peut toujours être annulée. Seuls des fichiers `.json` lisibles sont restaurés, jamais du code.

---

## 10. Tests

Les tests tournent automatiquement à chaque modification d'un fichier `.py`. Pour les lancer à la main : Actions → « Tests » → Run workflow.

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Ils couvrent le Coach, le chef d'orchestre, les évolutions et héros, les synergies, la fusion des historiques et la lecture des demandes.

---

## 11. Dépannage

| Problème | Piste |
|---|---|
| Le bot ne répond pas | Vérifier que `deckbot.yml` / `coach.yml` tournent (onglet Actions), que le bot a accès au salon et que les identifiants de salon sont les bons |
| Erreur 403 de l'API | La clé `CR_API_KEY` doit être créée pour l'IP du proxy RoyaleAPI |
| « Pas assez de données » pour un mode | Moins de 300 combats collectés : attendre quelques collectes (toutes les 6 h) |
| Pas d'image dans la réponse | `CartesImage.py` absent ou image de carte non téléchargée : la réponse reste en texte, rien de grave |
| Tâche programmée qui ne part pas | Vérifier le cron externe et le secret `DECLENCHEUR_TOKEN` ; tester le chef d'orchestre en mode **dry** |
| Installation du zip refusée sur les workflows | Créer le secret `INSTALL_TOKEN` (Contents + Workflows en lecture et écriture) |
| « Sauvegarde impossible après 5 essais » | Deux workflows ont écrit en même temps ; le passage suivant rattrape les données |


## Taux « à jours égaux » (16/12/2026)

Le taux moyen des combats collectés varie beaucoup d'un jour à l'autre (en guerre : 5 à 80 % selon le jour). Une carte ou une paire surtout jouée les « bons » jours paraissait meilleure qu'elle n'est. Depuis le 16/12, toutes les victoires sont comparées à la moyenne des combats du même jour avant de calculer les taux des cartes et les synergies (`_bases_jours`, `_recentre`). Effet sur les données du 13/12 : la synergie Bûcheron + Bandit passe de +15 à +5 points, et les paires de guerre jugées fiables de 231 à 56. La collecte note aussi désormais les combats par type et par jour (`t` dans les fichiers de données) pour trouver l'origine de ces écarts.
