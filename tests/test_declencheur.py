import datetime as dt
import glob
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import declencheur as d

UTC = dt.timezone.utc


def t(*a):
    return dt.datetime(*a, tzinfo=UTC)


class Cron(unittest.TestCase):
    def test_champs(self):
        c = d.lire_cron("20 */6 * * 4,5,6,0,1")
        self.assertEqual(c["heure"], {0, 6, 12, 18})
        self.assertEqual(c["js"], {0, 1, 4, 5, 6})
        self.assertEqual(d.lire_cron("23 8,9,10 * * *")["heure"], {8, 9, 10})
        self.assertEqual(d.lire_cron("49 8-10 * * *")["heure"], {8, 9, 10})
        self.assertEqual(d.lire_cron("0 9 * * 7")["js"], {0})

    def test_derniere_occurrence(self):
        # vendredi 11/12/2026 12:40 UTC
        now = t(2026, 12, 11, 12, 40)
        self.assertEqual(d.derniere_occurrence("17 * * * *", now, 4), t(2026, 12, 11, 12, 17))
        self.assertEqual(d.derniere_occurrence("30 9 * * 0,5,6", now, 4), t(2026, 12, 11, 9, 30))
        self.assertIsNone(d.derniere_occurrence("30 9 * * 0,5,6", now, 3))                 # 3 h 10 de retard : hors fenêtre
        self.assertIsNone(d.derniere_occurrence("30 9 * * 1", now, 6))                      # lundi seulement

    def test_jour_semaine(self):
        lundi = t(2026, 12, 14, 11, 5)
        self.assertEqual(d.derniere_occurrence("0 11 * * 1", lundi, 1), t(2026, 12, 14, 11, 0))
        dimanche = t(2026, 12, 13, 20, 30)
        self.assertEqual(d.derniere_occurrence("0 20 * * 0", dimanche, 1), t(2026, 12, 13, 20, 0))

    def test_frequent(self):
        self.assertTrue(d.est_frequent("*/5 * * * *"))
        self.assertTrue(d.est_frequent("*/10 * * * *"))
        self.assertFalse(d.est_frequent("17 * * * *"))
        self.assertFalse(d.est_frequent("20 */6 * * *"))


class Yaml(unittest.TestCase):
    def test_horaires_reels(self):
        racine = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        f = os.path.join(racine, ".github", "workflows", "deckbot.yml")
        self.assertEqual(d.horaires_du_yaml(open(f, encoding="utf-8").read()),
                         ["*/5 * * * *", "20 */6 * * *", "50 5 * * 1", "40 4,16 * * *"])

    def test_bloc(self):
        txt = """name: X
on:
  schedule:
    - cron: "17 7 * * *"

    - cron: '12 8 * * *'   # commentaire
  workflow_dispatch:
    inputs:
      a:
        default: "9 9 * * *"
jobs:
  x:
    steps: []
"""
        self.assertEqual(d.horaires_du_yaml(txt), ["17 7 * * *", "12 8 * * *"])
        self.assertEqual(d.horaires_du_yaml("on:\n  workflow_dispatch:\njobs:\n"), [])


class Decision(unittest.TestCase):
    def test_a_l_heure_rien(self):
        now = t(2026, 12, 11, 12, 50)
        self.assertEqual(d.a_declencher("hall_of_fame.yml", ["17 * * * *"], [(t(2026, 12, 11, 12, 21), "x")], now), [])

    def test_manque(self):
        now = t(2026, 12, 11, 12, 50)
        r = d.a_declencher("hall_of_fame.yml", ["17 * * * *"], [(t(2026, 12, 11, 11, 20), "x")], now)
        self.assertEqual(len(r), 1)

    def test_pas_trop_tot(self):
        now = t(2026, 12, 11, 12, 30)          # 13 min après 12:17 : GitHub peut encore arriver
        self.assertEqual(d.a_declencher("hall_of_fame.yml", ["17 * * * *"], [], now), [])

    def test_inputs_cartes_et_faits(self):
        now = t(2026, 12, 14, 9, 55)           # lundi
        r = d.a_declencher("cartes.yml", ["15 */6 * * *", "30 9 * * 1"], [], now)
        modes = {e["mode"] for _, e, _ in r}
        self.assertIn("report", modes)
        now = t(2026, 12, 14, 12, 55)
        r = d.a_declencher("faits.yml", ["10 10 * * *", "0 20 * * 0", "30 12 * * 1"], [], now)
        self.assertIn({"mode": "war"}, [e for _, e, _ in r])
        self.assertNotIn({"mode": "weekly"}, [e for _, e, _ in r])

    def test_deckbot_distingue_les_taches(self):
        now = t(2026, 12, 11, 12, 45)
        hor = ["*/5 * * * *", "20 */6 * * *", "50 5 * * 1", "40 4,16 * * *"]
        runs = [(t(2026, 12, 11, 12, 42), "cron */5 * * * *")]        # répondre a tourné, pas collect (12:20)
        r = d.a_declencher("deckbot.yml", hor, runs, now)
        self.assertEqual([e for _, e, _ in r], [{"mode": "collect"}])
        runs.append((t(2026, 12, 11, 12, 21), "cron 20 */6 * * *"))
        self.assertEqual(d.a_declencher("deckbot.yml", hor, runs, now), [])

    def test_deckbot_repondre_manque(self):
        now = t(2026, 12, 11, 12, 45)
        r = d.a_declencher("deckbot.yml", ["*/5 * * * *"], [(t(2026, 12, 11, 12, 20), "cron */5 * * * *")], now)
        self.assertEqual([e for _, e, _ in r], [{"mode": "repondre"}])

    def test_gta_et_analyse(self):
        now = t(2026, 12, 11, 12, 20)
        hor = ["17 7 * * *", "12 8 * * *", "42 9 * * *", "12 11 * * *", "42 12 * * *"]
        r = d.a_declencher("gta6-encyclopedia.yml", hor, [(t(2026, 12, 11, 11, 14), "x"), (t(2026, 12, 11, 7, 20), "x")], now)
        self.assertEqual(r, [])        # 11:12 a tourné (11:14) ; 12:42 pas encore l'heure
        r = d.a_declencher("gta6-encyclopedia.yml", hor, [], t(2026, 12, 11, 7, 50))
        self.assertEqual([e for _, e, _ in r], [{"operation": "collecte"}])
        r = d.a_declencher("analyse.yml", ["0 13 * * 1"], [], t(2026, 12, 14, 13, 40))
        self.assertEqual([e for _, e, _ in r], [{"mode": "normal"}])

    def test_retard_max(self):
        # bilan du jour à 9:30, vu à 14:00 : 4 h 30 de retard > 4 h, perdu
        self.assertEqual(d.a_declencher("bilan.yml", ["30 9 * * 0,5,6"], [], t(2026, 12, 11, 14, 0)), [])
        self.assertEqual(len(d.a_declencher("bilan.yml", ["30 9 * * 0,5,6"], [], t(2026, 12, 11, 12, 0))), 1)


class FauxGitHub:
    def __init__(self, fichiers, runs):
        self.fichiers, self.runs, self.envoyes = fichiers, runs, []

    def branche(self, depot):
        return "main"

    def fichiers_workflows(self, depot):
        return self.fichiers

    def lancements(self, depot, fichier, depuis):
        return [r for r in self.runs.get(fichier, []) if r[0] >= depuis]

    def declencher(self, depot, fichier, branche, entrees):
        self.envoyes.append((depot, fichier, branche, entrees))


class Passage(unittest.TestCase):
    def test_avec_les_vrais_yml(self):
        racine = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        fichiers = {os.path.basename(p): open(p, encoding="utf-8").read()
                    for p in glob.glob(os.path.join(racine, ".github", "workflows", "*.yml"))}
        gh = FauxGitHub(fichiers, {})
        faits, erreurs = d.passer(gh, ["x/y"], t(2026, 12, 11, 12, 45), sortie=lambda s: None)
        self.assertEqual(erreurs, [])
        fich = {f for _, f, _, _ in faits}
        self.assertIn("deckbot.yml", fich)
        self.assertNotIn("declencheur.yml", fich)       # ne se relance pas lui-même

    def test_dry_n_envoie_rien(self):
        gh = FauxGitHub({"hall_of_fame.yml": 'on:\n  schedule:\n    - cron: "17 * * * *"\njobs:\n'}, {})
        faits, _ = d.passer(gh, ["x/y"], t(2026, 12, 11, 12, 50), dry=True, sortie=lambda s: None)
        self.assertEqual(len(faits), 1)
        self.assertEqual(gh.envoyes, [])
        d.passer(gh, ["x/y"], t(2026, 12, 11, 12, 50), sortie=lambda s: None)
        self.assertEqual(gh.envoyes, [("x/y", "hall_of_fame.yml", "main", {})])


if __name__ == "__main__":
    unittest.main()
