import os, sys, unittest
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(1, os.environ.get("BILAN_DIR", RACINE))


class Signature(unittest.TestCase):
    def test_signature_stable_et_sensible(self):
        try:
            import GazetteSpeciale as S
        except ImportError:
            self.skipTest('GazetteSpeciale absent de ce dépôt')
        a = [{"kind": "stats", "id": 1, "form": "n", "changes": [("Hitpoints", "100", "110")], "quand": "LUNDI"}]
        b = [{"kind": "stats", "id": 1, "form": "n", "changes": [("Hitpoints", "100", "110")], "quand": "MARDI"}]
        c = [{"kind": "stats", "id": 1, "form": "n", "changes": [("Hitpoints", "100", "120")], "quand": "LUNDI"}]
        self.assertEqual(S.signature_edition(a), S.signature_edition(b))      # la date affichée ne compte pas
        self.assertNotEqual(S.signature_edition(a), S.signature_edition(c))
        self.assertEqual(S.signature_edition(a + c), S.signature_edition(c + a))   # l'ordre ne compte pas


class VoieDeck(unittest.TestCase):
    def test_complement_sans_doublon_et_filtres(self):
        try:
            import DeckBot as D
        except ImportError:
            self.skipTest('DeckBot absent de ce dépôt')
        recent = D.maintenant_utc().strftime("%Y%m%dT%H%M%S.000Z")
        def faux(path, params=None, tentatives=3):
            if path.endswith("rankings/clans"):
                return {"items": [{"tag": "#A"}, {"tag": "#B"}]}
            return {"items": [{"tag": "#P1", "trophies": 8000, "lastSeen": recent},
                              {"tag": "#P2", "trophies": 3000, "lastSeen": recent},
                              {"tag": "#P3", "trophies": 9000, "lastSeen": "20200101T000000.000Z"},
                              {"tag": "#X", "trophies": 9000, "lastSeen": recent}]}
        vieux, D.api_get = D.api_get, faux
        try:
            r = D.joueurs_voie_complement({"#X"})
        finally:
            D.api_get = vieux
        self.assertEqual(r, ["#P1"])


if __name__ == "__main__":
    unittest.main()