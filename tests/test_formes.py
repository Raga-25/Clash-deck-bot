"""Codage des formes de cartes : evolutionLevel 1 = évolution, 2 = héros (vérifié sur de vrais combats)."""
import importlib
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def charger(nom):
    try:
        return importlib.import_module(nom)
    except ImportError:
        return None


class Formes(unittest.TestCase):
    def test_forme_carte_dans_chaque_module(self):
        trouves = 0
        for nom in ("DeckBot", "Gdc", "Deck", "Cartes"):
            m = charger(nom)
            if m is None or not hasattr(m, "forme_carte"):
                continue
            trouves += 1
            f = m.forme_carte
            self.assertEqual(f({"name": "Zap"}), "n", nom)
            self.assertEqual(f({"evolutionLevel": 1}), "e", nom)
            self.assertEqual(f({"evolutionLevel": 2}), "h", nom)      # le Knight en héros n'est plus pris pour une évolution
        if not trouves:
            self.skipTest("aucun module concerné dans ce dépôt")

    def test_slots_et_profil(self):
        m = charger("DeckBot")
        if m is None:
            self.skipTest("DeckBot absent")
        self.assertEqual([m.slot_carte({"evolutionLevel": n}) for n in (None, 1, 2)], [0, 1, 2])
        profil = {1: {"evolutionLevel": 3}, 2: {"evolutionLevel": 2}, 3: {"evolutionLevel": 1}, 4: {}}
        self.assertEqual([m.evolution_possedee(i, profil, {}) for i in (1, 2, 3, 4)], [True, False, True, False])
        self.assertEqual([m.hero_possede(i, profil, {}) for i in (1, 2, 3, 4)], [True, True, False, False])
        self.assertEqual(m.formes_non_possedees([1, 2, 3], [1, 1, 1], profil), [2])   # 2 n'a que le héros, pas l'évolution


if __name__ == "__main__":
    unittest.main()