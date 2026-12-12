import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import DeckBot as d  # noqa: E402
import fusion_git as f  # noqa: E402


def journal(debut, n):
    return [{"battleTime": f"20261212T{h:02d}0000.000Z"} for h in range(debut, debut + n)]


class Trous(unittest.TestCase):
    def test_journal_plein_et_tout_nouveau_est_un_trou(self):
        self.assertTrue(d.trou_possible(journal(0, 25), "20261211T230000.000Z"))

    def test_journal_qui_rejoint_la_collecte_precedente_nest_pas_un_trou(self):
        self.assertFalse(d.trou_possible(journal(0, 25), "20261212T050000.000Z"))

    def test_journal_incomplet_nest_pas_un_trou(self):
        self.assertFalse(d.trou_possible(journal(0, 10), "20261211T230000.000Z"))

    def test_suivi_par_jour(self):
        data = {}
        d.noter_trous(data, 3, 100, "2026-12-12")
        d.noter_trous(data, 1, 100, "2026-12-12")
        self.assertEqual(data["trous"]["2026-12-12"], [4, 200, 2])
        for j in range(40):
            d.noter_trous(data, 0, 1, f"2027-01-{j % 28 + 1:02d}" if j < 28 else f"2027-02-{j - 27:02d}")
        self.assertEqual(len(data["trous"]), d.JOURS_SUIVI_TROUS)


class Fusion(unittest.TestCase):
    def test_garde_tous_les_combats_et_les_cartes(self):
        a = {"nom": "A", "maj": "2026-12-12T10", "cartes": {"1": ["X", 3]}, "combats": [["t1"], ["t2"]]}
        b = {"nom": "B", "maj": "2026-12-12T11", "cartes": {"2": ["Y", 4]}, "combats": [["t2"], ["t3"]]}
        m = f.fusionner(a, b)
        self.assertEqual([r[0] for r in m["combats"]], ["t1", "t2", "t3"])
        self.assertEqual(set(m["cartes"]), {"1", "2"})
        self.assertEqual(m["nom"], "B")            # la version la plus récente donne le nom

    def test_fichier_supprime_dun_cote_garde_lautre(self):
        a = {"maj": "x", "combats": [["t1"]]}
        self.assertEqual(f.fusionner(None, a), a)
        self.assertEqual(f.fusionner(a, None), a)


if __name__ == "__main__":
    unittest.main()
