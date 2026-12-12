"""Synergies et winrate des decks selon la forme des cartes (normale / évolution / héros)."""
import json
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import DeckBot as d


def fabrique_paires(parties):
    """parties : liste de (ids, formes, victoire, nombre)."""
    p = {"version": 1, "days": {}}
    for ids, formes, vic, n in parties:
        for _ in range(n):
            d.compter_paires(p, "2026-12-10", "classe", sorted(ids), vic, formes)
    d._DECKS_DU_JOUR.clear()
    d._DECKS_FORMES_DU_JOUR.clear()
    return p


class Cles(unittest.TestCase):
    def test_cle_deck_formes_aller_retour(self):
        cle = d.cle_deck_formes([3, 1, 2], {1: "h", 2: "e", 3: "n"})
        self.assertEqual(cle, "1h,2e,3")
        self.assertEqual(d.lire_cle_deck_formes(cle), ([1, 2, 3], {1: "h", 2: "e"}))

    def test_cle_paire_triee(self):
        self.assertEqual(d.cle_paire_formes(9, 4, {9: "h"}), "4:n-9:h")


class Synergies(unittest.TestCase):
    def setUp(self):
        random.seed(1)
        ids = list(range(1, 9))
        autres = list(range(1, 7)) + [20, 21]
        parties = []
        # héros 1 + évo 2 ensemble : 70 % sur 300 parties ; les autres variantes ~50 %
        parties += [(ids, {1: "h", 2: "e"}, True, 210), (ids, {1: "h", 2: "e"}, False, 90)]
        parties += [(ids, {}, True, 400), (ids, {}, False, 400)]
        parties += [(autres, {1: "h"}, True, 100), (autres, {1: "h"}, False, 100)]
        parties += [(autres, {2: "e"}, True, 100), (autres, {2: "e"}, False, 100)]
        parties += [(autres, {}, True, 600), (autres, {}, False, 600)]
        self.paires = fabrique_paires(parties)

    def test_compteurs_formes(self):
        m = self.paires["days"]["2026-12-10"]["classe"]
        self.assertEqual(m["cf"]["1:h"], [500, 310])
        self.assertEqual(m["pf"]["1:h-2:e"], [300, 210])
        self.assertNotIn("1:n-2:n", m["pf"])          # normal + normal : déjà dans « p »

    def test_synergie_avec_formes_et_repli(self):
        syn = d.calculer_synergies(self.paires)
        self.assertEqual(syn["version"], 3)
        kf = "1:h-2:e"
        self.assertIn(kf, syn["formes"]["global"])
        # la paire Chevalier héros + évo vaut plus que la paire sans forme
        avec = d.synergie_paire(1, 2, syn, "classe", {1: "h", 2: "e"})
        sans = d.synergie_paire(1, 2, syn, "classe")
        self.assertGreater(avec, sans)
        self.assertGreater(avec, 0.03)
        # une forme jamais vue : repli sur la paire sans forme
        self.assertEqual(d.synergie_paire(1, 2, syn, "classe", {1: "e"}), sans)
        self.assertEqual(d.synergie_paire(1, 2, syn, "classe", {}), sans)

    def test_lignes_precisent_la_forme(self):
        syn = {"version": 2, "global": {}, "modes": {"classe": {}},
               "formes": {"global": {}, "modes": {"classe": {"1:h-2:e": 0.02}}}}
        l = d.lignes_synergie([1, 2], syn, "classe", lambda i: f"C{i}", {1: "h", 2: "e"})
        self.assertTrue(l and "C1 (Héros) + C2 (Evo)" in l[0])

    def test_ancien_format_sans_formes(self):
        syn = {"version": 1, "global": {"1-2": 0.01}, "modes": {"classe": {}}}
        self.assertEqual(d.synergie_paire(1, 2, syn, "classe", {1: "h"}), 0.01)
        self.assertEqual(d.synergie_paire(1, 2, None, "classe", {1: "h"}), 0.0)

    def test_peu_de_parties_ignore(self):
        p = fabrique_paires([(list(range(1, 9)), {1: "h"}, True, 10), (list(range(1, 9)), {}, False, 500)])
        syn = d.calculer_synergies(p)
        self.assertEqual(syn["formes"]["global"], {})


class DecksFormes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        d.DOSSIER = self.tmp
        self.ids = list(range(1, 9))
        data = {"days": {}, "duels": {}, "formes": {}, "decks_formes": {"2026-12-10": {"classe": {
            "1h,2e,3,4,5,6,7,8": [40, 28],     # 70 %
            "1h,2,3,4,5,6,7,8": [60, 33],      # 55 %
            "1,2,3,4,5,6,7,8": [100, 50],      # 50 %
            "1e,2,3,4,5,6,7,8": [5, 5],        # trop peu de parties
        }}}}
        json.dump(data, open(os.path.join(self.tmp, d.FICHIER_DECKS), "w"))

    def test_forme_deck_observee(self):
        fd = d.forme_deck_observee(self.ids, {1: "h", 2: "e"}, "classe")
        self.assertEqual((fd["g"], fd["w"]), (40, 28))
        self.assertIsNone(d.forme_deck_observee(self.ids, {1: "e"}, "classe"))      # 5 parties : trop peu
        self.assertIsNone(d.forme_deck_observee(self.ids, {1: "h"}, "gdc"))

    def test_meilleure_version_prend_la_meilleure_combinaison_observee(self):
        stats = {i: {"name": f"C{i}", "elixir": 3, "games": 500, "wr": 0.5} for i in self.ids}
        profil = {i: {"id": i, "evolutionLevel": 3, "level": 16, "maxLevel": 16} for i in self.ids}
        mv = d.meilleure_version(self.ids, {}, profil, stats, "classe")
        self.assertEqual(mv["slots"], {1: 2, 2: 1})
        self.assertEqual(mv["observe"], {"g": 40, "w": 28})
        # sans le héros de la carte 1 : on ne propose pas une forme qu'on ne possède pas
        profil[1]["evolutionLevel"] = 0
        mv = d.meilleure_version(self.ids, {}, profil, stats, "classe")
        self.assertNotIn(1, mv["slots"])

    def test_sauvegarde_decks_formes(self):
        d._DECKS_FORMES_DU_JOUR.clear()
        p = {"version": 1, "days": {}}
        d.compter_paires(p, d.aujourdhui_utc().strftime("%Y-%m-%d"), "classe", self.ids, True, {1: "h"})
        d.sauver_decks()
        data = d.charger_decks()
        jour = data["decks_formes"][d.aujourdhui_utc().strftime("%Y-%m-%d")]
        self.assertEqual(jour["classe"]["1h,2,3,4,5,6,7,8"], [1, 1])


if __name__ == "__main__":
    unittest.main()