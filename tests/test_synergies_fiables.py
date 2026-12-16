"""Synergies : collecte de la force attendue du deck, calcul « en plus du deck », lissage mesuré et paires citables."""
import os
import random
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import DeckBot as d


def jouer(p, jour, ids, victoire, attendu=None):
    d.compter_paires(p, jour, "classe", sorted(ids), victoire, None, attendu)


class Collecte(unittest.TestCase):
    def tearDown(self):
        d._DECKS_DU_JOUR.clear()

    def test_ancien_et_nouveau_format(self):
        p = {"version": 1, "days": {}}
        jouer(p, "2026-12-10", range(1, 9), True)                 # ancien format : [g, v]
        jouer(p, "2026-12-10", range(1, 9), False, 0.55)          # nouveau : [g, v, g_attendu, somme_attendus]
        m = p["days"]["2026-12-10"]["classe"]
        self.assertEqual(m["p"]["1-2"], [2, 1, 1, 0.55])
        self.assertEqual(m["be"], 1)
        b, w, cartes, duos = d._somme(p, {"classe"})              # l'ancien calcul lit toujours les deux formats
        self.assertEqual((b, w, duos["1-2"]), (2, 1, [2, 1]))
        be, cartes_d, duos_d = d._somme_deck(p, {"classe"})
        self.assertEqual(be, 1)
        self.assertEqual(duos_d["1-2"][0], 1)
        self.assertAlmostEqual(cartes_d["1"][0], 1.0)              # 7 paires du combat / 7


class MethodeDeck(unittest.TestCase):
    """Une paire jouée dans un deck très fort ne doit pas paraître « en synergie » avec la méthode deck."""

    def setUp(self):
        r = random.Random(3)
        self.p = {"version": 1, "days": {}}
        for k in range(4000):
            jour = f"2026-12-{1 + (k // 7) % 10:02d}"          # chaque jour mêle decks forts et faibles
            if k % 2:
                ids, attendu = [1, 2, 3, 4, 5, 6, 7, 8], 0.70       # deck fort : 70 % attendu, la paire 1-2 n'apporte rien
            else:
                ids, attendu = [1, 9, 10, 11, 12, 13, 14, 15] if k % 4 else [2, 16, 17, 18, 19, 20, 21, 22], 0.45
            jouer(self.p, jour, ids, r.random() < attendu, attendu)
        d._DECKS_DU_JOUR.clear()

    def test_force_du_deck_retiree(self):
        cartes = d._lifts_globaux(self.p, "cartes", 50)
        deck = d._lifts_globaux(self.p, "deck", 50)
        self.assertGreater(cartes["1-2"][1], 0.05)                 # ancien calcul : fausse synergie (deck fort)
        self.assertLess(abs(deck["1-2"][1]), 0.04)                 # nouveau : rien de plus que la force du deck

    def test_bascule_de_methode(self):
        with mock.patch.object(d, "COMBATS_METHODE_DECK", 1000):
            self.assertEqual(d.calculer_synergies(self.p)["methode"], "deck")
        with mock.patch.object(d, "COMBATS_METHODE_DECK", 10 ** 9):
            self.assertEqual(d.calculer_synergies(self.p)["methode"], "cartes")


class JoursEgaux(unittest.TestCase):
    """Le taux moyen varie selon le jour : une paire surtout jouée les « bons » jours ne doit pas paraître en synergie."""

    def test_paire_des_bons_jours(self):
        r = random.Random(5)
        p = {"version": 1, "days": {}}
        for k in range(6000):
            bon = k % 2 == 0                                       # un jour sur deux, tout le monde gagne 80 % (biais de collecte)
            jour = f"2026-12-{1 + (k % 10):02d}"
            taux = 0.8 if bon else 0.3
            if bon and k % 4 == 0:
                ids = [1, 2, 3, 4, 5, 6, 7, 8]                     # la paire 1-2 n'est jouée que les bons jours
            else:
                ids = [1, 9, 10, 11, 12, 13, 14, 15] if k % 3 else [2, 16, 17, 18, 19, 20, 21, 22]
            jouer(p, jour, ids, r.random() < taux)
        d._DECKS_DU_JOUR.clear()
        lift = d._lifts_globaux(p, "cartes", 50)["1-2"][1]
        self.assertLess(abs(lift), 0.04)                           # avant la correction : environ +0,25

    def test_stats_cartes_a_jours_egaux(self):
        data = {"cards": {}, "days": {"2026-12-01": {"b": 100, "w": 80, "c": {"1": [100, 80], "2": [10, 8]}},
                                      "2026-12-02": {"b": 100, "w": 20, "c": {"1": [100, 20], "2": [90, 18]}}}}
        par, p0, n = d.stats_cartes(data)
        self.assertAlmostEqual(p0, 0.5)
        self.assertAlmostEqual(par[2]["wr"], par[1]["wr"], places=2)   # la carte 2 n'est ni meilleure ni pire : même taux que le jour


class Citation(unittest.TestCase):
    def test_seules_les_paires_citables(self):
        syn = {"global": {"1-2": 0.05, "3-4": 0.06}, "modes": {}, "citables": {"global": ["1-2"], "modes": {}}}
        lignes = d.lignes_synergie([1, 2, 3, 4, 5, 6, 7, 8], syn, "classe", str)
        self.assertEqual(len(lignes), 1)
        self.assertIn("1 + 2", lignes[0])
        ancien = dict(syn)
        ancien.pop("citables")                                     # ancien fichier : comportement d'avant
        self.assertIn("3 + 4", d.lignes_synergie([1, 2, 3, 4, 5, 6, 7, 8], ancien, "classe", str)[0])

    def test_citable(self):
        self.assertTrue(d._citable(2000, 0.05, 0.04))
        self.assertFalse(d._citable(100, 0.05, 0.04))              # écart dans la marge du hasard
        self.assertFalse(d._citable(5000, 0.008, 0.007))           # moins d'un point


if __name__ == "__main__":
    unittest.main()
