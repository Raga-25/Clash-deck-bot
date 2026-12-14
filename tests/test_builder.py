import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("CR_API_KEY", "x")
import DeckBot as D
import Builder as B


class Catalogue(unittest.TestCase):
    def test_categories_de_25_cartes_au_plus(self):
        cartes = [{"id": 26000000 + k, "name": f"Troupe{k:03d}", "elixirCost": 3} for k in range(60)]
        cartes += [{"id": 26000021, "name": "Hog Rider", "elixirCost": 4}, {"id": 28000011, "name": "The Log", "elixirCost": 2}]
        cats = B.categoriser(cartes)
        self.assertTrue(all(len(c["cartes"]) <= 25 for c in cats))
        self.assertEqual(sum(len(c["cartes"]) for c in cats), 62)
        noms = {c["nom"]: [x[1] for x in c["cartes"]] for c in cats}
        self.assertIn("Chevaucheur de cochon", noms["Conditions de victoire"])
        self.assertIn("La Bûche", noms["Petits sorts"])


class Choix(unittest.TestCase):
    def test_decks_assez_differents(self):
        a = {"cartes": list(range(8))}
        self.assertFalse(B.assez_different(list(range(1, 9)), [a]))
        self.assertTrue(B.assez_different([0, 1, 2, 3, 4, 10, 11, 12], [a]))

    def test_ids(self):
        self.assertEqual(B.ids("26000021, 28000011;x"), [26000021, 28000011])


class Construction(unittest.TestCase):
    def test_vrai_calcul_si_donnees(self):
        data, _ = D.donnees_du_mode("classe") if os.path.exists("data_classe.json") else (None, None)
        if not data or sum(j["b"] for j in data["days"].values()) < D.MIN_COMBATS_MODE:
            self.skipTest("pas de données de combats ici")
        stats, p0, _ = D.stats_cartes(data)
        nid = {v["name"]: k for k, v in stats.items()}
        profil = [{"id": k, "name": v["name"], "level": 16, "maxLevel": 16, "elixirCost": v["elixir"]} for k, v in stats.items()]
        ancien = D.api_get
        D.api_get = lambda p, params=None: {"name": "Test", "cards": profil} if p.startswith("/players") else None
        try:
            decks, st, _ = B.construire("classe", "#TEST", [nid["Hog Rider"]], [nid["Golem"]])
        finally:
            D.api_get = ancien
        self.assertTrue(1 <= len(decks) <= 3)
        for d in decks:
            self.assertEqual(len(d["cartes"]), 8)
            self.assertIn(nid["Hog Rider"], d["cartes"])
            self.assertNotIn(nid["Golem"], d["cartes"])


if __name__ == "__main__":
    unittest.main()
