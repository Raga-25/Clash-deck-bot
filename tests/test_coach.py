"""Tests du coach (Coach.py) : lecture des combats, historique, plan d'action, découpage des messages, et rapport complet
sur des combats fabriqués (aucun appel réseau, aucune écriture hors d'un dossier temporaire)."""
import copy
import datetime
import os
import random
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import DeckBot as d  # noqa: E402
import Coach as C  # noqa: E402

CARTES = [(26000000 + i, f"Carte{i}", 2 + i % 5) for i in range(30)]


def carte(i, niv=13, forme=0):
    cid, nom, el = CARTES[i]
    return {"id": cid, "name": nom, "level": niv, "maxLevel": 16, "elixirCost": el, "evolutionLevel": forme}


def combat_brut(t, mes, adv, c1, c2, type_="PvP", trophees=None, fuite=1.2):
    return {"battleTime": t.strftime("%Y%m%dT%H%M%S.000Z"), "type": type_,
            "team": [{"crowns": c1, "cards": mes, "trophyChange": trophees, "elixirLeaked": fuite}],
            "opponent": [{"crowns": c2, "cards": adv}]}


def fabriquer(n=60, graine=1):
    r = random.Random(graine)
    t0 = datetime.datetime(2026, 12, 1, 8, tzinfo=datetime.timezone.utc)
    brut = []
    mon_deck = [carte(i) for i in range(8)]
    for k in range(n):
        adv = [carte(i, niv=r.choice([12, 13, 14])) for i in r.sample(range(8, 30), 8)]
        c1, c2 = r.choice([(1, 0), (3, 0), (0, 1), (2, 1), (0, 3), (1, 1)])
        brut.append(combat_brut(t0 + datetime.timedelta(minutes=37 * k), copy.deepcopy(mon_deck), adv, c1, c2,
                                type_=r.choice(["PvP", "pathOfLegend"]), trophees=r.choice([30, -30, None]), fuite=r.random() * 3))
    return brut


class LectureCombats(unittest.TestCase):
    def test_filtre_et_tri(self):
        brut = fabriquer(5)
        brut.append({"battleTime": "20261201T090000.000Z", "team": [{}, {}], "opponent": [{}, {}]})   # 2c2 : ignoré
        brut.reverse()
        res = C.lire_combats(brut)
        self.assertEqual(len(res), 5)
        self.assertEqual([c["t"] for c in res], sorted(c["t"] for c in res))
        for c in res:
            self.assertEqual(c["win"], c["c1"] > c["c2"])
            self.assertEqual(c["loss"], c["c1"] < c["c2"])

    def test_compacter_decompacter(self):
        c = C.lire_combats(fabriquer(1))[0]
        table = {}
        relu = C.decompacter(C.compacter(c, table), table)
        for k in ("t", "mode", "win", "loss", "c1", "c2", "trophees"):
            self.assertEqual(relu[k], c[k])
        self.assertEqual([x["id"] for x in relu["mes"]], [x["id"] for x in c["mes"]])


class Historique(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.p = mock.patch.object(d, "DOSSIER", self.tmp)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_doublons_et_limite(self):
        combats = C.lire_combats(fabriquer(40))
        tous, n = C.maj_histo("#ABC", "Moi", combats[:30])
        self.assertEqual((len(tous), n), (30, 30))
        tous, n = C.maj_histo("#ABC", "Moi", combats[20:])       # 10 déjà connus
        self.assertEqual((len(tous), n), (40, 10))
        with mock.patch.object(C, "MAX_COMBATS_HISTO", 25):
            tous, _ = C.maj_histo("#ABC", "Moi", C.lire_combats(fabriquer(45, graine=2))[-5:])
        self.assertEqual(len(tous), 25)
        self.assertEqual(tous, sorted(tous, key=lambda c: c["t"]))


class PlanEtMessages(unittest.TestCase):
    def test_priorites(self):
        p = C.Priorites()
        p.ajouter("a", "A : x", 0.05, 20)
        p.ajouter("b", "B : y", 0.20, 20, solide=False)          # pas solide : jamais dans le plan
        p.ajouter("niveaux", "Niveaux : un", 0.01, 5)
        p.ajouter("niveaux", "Niveaux : deux", 0.10, 30)          # fusionné avec le premier
        self.assertEqual(len(p.liste), 2)
        cl = p.classes()
        self.assertTrue(cl[0].startswith("Niveaux : un\n↳ deux"))
        self.assertEqual(cl[1], "A : x")

    def test_regrouper(self):
        embeds = [{"title": "t", "description": "x" * 2000} for _ in range(7)]
        groupes = C.regrouper(embeds)
        self.assertEqual(sum(len(g) for g in groupes), 7)
        for g in groupes:
            self.assertLessEqual(len(g), 10)
            self.assertLessEqual(sum(len(e["title"]) + len(e["description"]) for e in g), 5800)
        self.assertEqual(len(C.regrouper([{"title": "", "description": ""}] * 25)), 3)

    def test_normaliser_tag(self):
        self.assertEqual(C.normaliser_tag(" #abc123 "), "#ABC123")
        self.assertEqual(C.normaliser_tag("uv88rr0yr"), "#UV88RR0YR")
        self.assertIsNone(C.normaliser_tag("#ab cd"))

    def test_z_ecart(self):
        self.assertGreater(C.z_ecart(50, 40, 50, 20), C.Z_MIN)
        self.assertLess(C.z_ecart(50, 20, 50, 40), 0)
        self.assertEqual(C.z_ecart(0, 0, 10, 5), 0.0)
        self.assertEqual(C.tendance(5), "")


class Rapport(unittest.TestCase):
    """Rapport complet sur des combats fabriqués : l'analyse de deck (données de DeckBot) est remplacée par un texte fixe."""

    def construire(self, brut, profil):
        def api(path, params=None, tentatives=3):
            if path.endswith("/battlelog"):
                return copy.deepcopy(brut[-25:])
            if path.startswith("/players/"):
                return copy.deepcopy(profil)
            return None
        tmp = tempfile.mkdtemp()
        with mock.patch.object(d, "DOSSIER", tmp), mock.patch.object(d, "api_get", api), \
             mock.patch.object(d, "construire_reponse", lambda *a, **k: ("analyse du deck", None)), \
             mock.patch.object(d, "donnees_du_mode", lambda mode: (None, "introuvable")):
            C.maj_histo("#ABC", "Moi", C.lire_combats(brut))       # historique déjà rempli
            return C.construire("#ABC")

    def test_rapport_complet(self):
        profil = {"name": "Moi", "wins": 900, "losses": 700, "cards": [carte(i) for i in range(30)],
                  "currentPathOfLegendSeasonResult": {"leagueNumber": 5, "trophies": 1500}}
        texte, embeds = self.construire(fabriquer(80), profil)
        self.assertIsNone(texte)
        titres = [e["title"] for e in embeds]
        self.assertTrue(titres[0].startswith("🧠 Coach de Moi"))
        self.assertIn("🔬 Comment tu joues", titres)
        self.assertTrue(any(t.startswith("🔎 Ton deck principal") for t in titres))
        for e in embeds:
            self.assertLessEqual(len(e.get("description", "")), 4096)
        for g in C.regrouper(embeds):
            self.assertLessEqual(len(g), 10)

    def test_trop_peu_de_combats(self):
        texte, embeds = self.construire(fabriquer(4), {"name": "Moi", "cards": []})
        self.assertEqual(embeds, [])
        self.assertIn("4 combats", texte)

    def test_joueur_introuvable(self):
        with mock.patch.object(d, "api_get", lambda *a, **k: None):
            texte, embeds = C.construire("#ZZZ")
        self.assertEqual(embeds, [])
        self.assertIn("#ZZZ", texte)



class Statistiques(unittest.TestCase):
    """Le coach ne doit pas inventer de faiblesses : un joueur dont les résultats sont dus au hasard n'a (presque) jamais
    de « carte bête noire », alors qu'une vraie faiblesse nette est trouvée."""

    def combats(self, n, graine, carte_piege=None, p_piege=0.5):
        r = random.Random(graine)
        t0 = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
        res = []
        for k in range(n):
            adv = [carte(i) for i in r.sample(range(30), 8)]
            p = p_piege if carte_piege is not None and any(x["id"] == CARTES[carte_piege][0] for x in adv) else 0.5
            win = r.random() < p
            res.append({"t": t0 + datetime.timedelta(minutes=50 * k), "mode": "classe", "win": win, "loss": not win,
                        "c1": 1 if win else 0, "c2": 0 if win else 1, "trophees": None, "fuite": 1.0,
                        "mes": [carte(i) for i in range(8)], "adv": adv})
        return res

    def test_z_corrige(self):
        self.assertEqual(C.z_corrige(2.0, 1), 2.0)
        self.assertLess(C.z_corrige(2.0, 30), 2.0)
        self.assertAlmostEqual(C.z_corrige(C._NORMALE.inv_cdf(1 - 0.05 / 10), 10), C._NORMALE.inv_cdf(0.95), places=6)

    def test_pas_de_fausse_carte(self):
        citees = sum(bool(C.betes_noires(self.combats(150, g))[2]) for g in range(40))
        self.assertLessEqual(citees, 3)                        # au plus ~5 % des joueurs « au hasard »

    def test_vraie_faiblesse_trouvee(self):
        trouvees = 0
        for g in range(20):
            noires = C.betes_noires(self.combats(200, 100 + g, carte_piege=3, p_piege=0.15))[2]
            trouvees += any(e["nom"] == CARTES[3][1] for e in noires)
        self.assertGreaterEqual(trouvees, 16)

    def test_creneaux_au_hasard(self):
        neutres = sum(C.moments(self.combats(150, g))[0] != "ok" for g in range(40))
        self.assertGreaterEqual(neutres, 37)


class WinrateRetenu(unittest.TestCase):
    def test_melange_reel_et_estimation(self):
        stats = {CARTES[i][0]: {"wr": 0.6, "games": 1000, "name": CARTES[i][1]} for i in range(8)}
        ids = [CARTES[i][0] for i in range(8)]
        self.assertEqual(d.winrate_retenu(ids, 0.6, None, stats, 0.58, None), (0.6, 0))
        peu = {"type": "exact", "g": 50, "w": 25}
        self.assertEqual(d.winrate_retenu(ids, 0.6, peu, stats, 0.58, None)[1], 0)      # trop peu de parties réelles
        beaucoup = {"type": "exact", "g": 1600, "w": 800}
        v, g = d.winrate_retenu(ids, 0.6, beaucoup, stats, 0.58, None)
        self.assertEqual(g, 1600)
        self.assertAlmostEqual(v, (400 * 0.6 + 1600 * 0.5) / 2000)
        self.assertEqual(d.winrate_retenu(ids, 0.6, dict(beaucoup, type="proche"), stats, 0.58, None)[1], 0)


if __name__ == "__main__":
    unittest.main()


class Bouton(unittest.TestCase):
    def test_reponse_en_plusieurs_messages_prives(self):
        import os as _os
        appels = []

        class R:
            status_code = 200
            text = ""
        ancien_req, ancien_c = C.d.requests.request, C.construire
        C.d.requests.request = lambda m, url, **kw: appels.append((m, url, kw)) or R()
        C.construire = lambda tag: (None, [{"title": f"Partie {k}", "description": "x" * 1500} for k in range(8)])
        _os.environ.update(APPLICATION_ID="1", JETON="tok", TAG="#abc123")
        try:
            C.bouton()
        finally:
            C.d.requests.request, C.construire = ancien_req, ancien_c
        self.assertEqual(appels[0][0], "PATCH")
        self.assertTrue(appels[0][1].endswith("/webhooks/1/tok/messages/@original"))
        suites = [a for a in appels if a[0] == "POST"]
        self.assertTrue(suites)
        self.assertTrue(all(a[2]["json"]["flags"] == 64 for a in suites))      # suite visible par le joueur seul
        self.assertEqual(suites[-1][2]["json"]["components"][0]["components"][0]["custom_id"], "co:start")
