import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import deja_lance as d  # noqa: E402

UTC = dt.timezone.utc


def run(i, cree, titre, event="workflow_dispatch", conclusion="success", status="completed"):
    return {"id": i, "run_number": i, "created_at": cree, "display_title": titre, "event": event,
            "conclusion": conclusion, "status": status}


class Horaires(unittest.TestCase):
    def test_heure_prevue(self):
        now = dt.datetime(2026, 12, 13, 2, 49, tzinfo=UTC)            # dimanche, très en retard
        self.assertEqual(d.heure_prevue("50 9 * * 0,5,6", now), dt.datetime(2026, 12, 12, 9, 50, tzinfo=UTC))
        self.assertEqual(d.heure_prevue("23 * * * 5,6,0", now), dt.datetime(2026, 12, 13, 2, 23, tzinfo=UTC))
        self.assertEqual(d.heure_prevue("*/5 * * * *", now), dt.datetime(2026, 12, 13, 2, 45, tzinfo=UTC))

    def test_fenetre_des_bilans(self):
        self.assertEqual(d.debut_fenetre("bilan.yml", dt.datetime(2026, 12, 12, 9, 50, tzinfo=UTC)),
                         dt.datetime(2026, 12, 12, 9, 40, tzinfo=UTC))
        self.assertEqual(d.debut_fenetre("bilan_beta.yml", dt.datetime(2026, 12, 14, 11, 10, tzinfo=UTC)),
                         dt.datetime(2026, 12, 14, 10, 30, tzinfo=UTC))
        self.assertEqual(d.debut_fenetre("warroom.yml", dt.datetime(2026, 12, 12, 9, 23, tzinfo=UTC)),
                         dt.datetime(2026, 12, 12, 9, 21, tzinfo=UTC))


class Decision(unittest.TestCase):
    debut = dt.datetime(2026, 12, 12, 9, 40, tzinfo=UTC)

    def couvert(self, lancements, moi=100, expr="50 9 * * 0,5,6", fichier="bilan.yml"):
        return d.couvert_par(lancements, moi, expr, fichier, self.debut)

    def test_cron_job_ou_rattrapage_deja_fait(self):
        self.assertIsNotNone(self.couvert([run(90, "2026-12-12T09:50:05Z", "dispatch normal")]))
        self.assertIsNotNone(self.couvert([run(120, "2026-12-12T10:20:00Z", "dispatch normal", status="in_progress", conclusion=None)]))

    def test_rien_avant(self):
        self.assertIsNone(self.couvert([]))
        self.assertIsNone(self.couvert([run(90, "2026-12-12T09:30:00Z", "dispatch normal")]))          # avant la fin de journée

    def test_echec_ou_republication_ne_comptent_pas(self):
        self.assertIsNone(self.couvert([run(90, "2026-12-12T09:51:00Z", "dispatch normal", conclusion="failure")]))
        self.assertIsNone(self.couvert([run(90, "2026-12-12T09:51:00Z", "dispatch republication jour saison 138 guerre 2 jour 1")]))

    def test_deux_lancements_programmes_le_premier_publie(self):
        l = [run(100, "2026-12-12T09:52:00Z", "cron 50 9 * * 0,5,6", event="schedule", status="in_progress", conclusion=None),
             run(101, "2026-12-12T09:52:01Z", "cron 50 9 * * 0,5,6", event="schedule", status="in_progress", conclusion=None)]
        self.assertIsNone(d.couvert_par(l, 100, "50 9 * * 0,5,6", "bilan.yml", self.debut))
        self.assertIsNotNone(d.couvert_par(l, 101, "50 9 * * 0,5,6", "bilan.yml", self.debut))

    def test_autre_tache_du_meme_workflow_ne_compte_pas(self):
        debut = dt.datetime(2026, 12, 12, 12, 18, tzinfo=UTC)
        l = [run(5, "2026-12-12T12:21:00Z", "dispatch repondre"), run(6, "2026-12-12T12:22:00Z", "dispatch apercu")]
        self.assertIsNone(d.couvert_par(l, 100, "20 */6 * * *", "deckbot.yml", debut))
        l.append(run(7, "2026-12-12T12:25:00Z", "dispatch collect"))
        self.assertIsNotNone(d.couvert_par(l, 100, "20 */6 * * *", "deckbot.yml", debut))
        self.assertIsNone(d.couvert_par([run(8, "2026-12-12T12:25:00Z", "dispatch apercu")], 100, "40 12 * * 1", "gdc.yml", debut))

    def test_bilan_beta_modes(self):
        for titre in ("dispatch auto", "dispatch live", "cron 0 10 * * 0,5,6"):
            self.assertIsNotNone(d.couvert_par([run(5, "2026-12-12T10:01:00Z", titre)], 100, "0 10 * * 0,5,6", "bilan_beta.yml", self.debut))


if __name__ == "__main__":
    unittest.main()


def test_panne_passagere_discord(monkeypatch):
    """Erreur 500 de Discord : on réessaie, puis on s'arrête sans échec (le prochain passage reprendra)."""
    import DeckBot as d

    class R:
        def __init__(self, code):
            self.status_code, self.text = code, "{}"

        def json(self):
            return {}
    appels = []
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    monkeypatch.setattr(d.requests, "request", lambda m, u, **k: appels.append(m) or R(500))
    assert d.discord("GET", "/x")[0] == 500 and len(appels) == 4
    appels.clear()
    assert d.discord("POST", "/x")[0] == 500 and len(appels) == 1          # pas de nouvel envoi : risque de doublon
    monkeypatch.setattr(d, "BOT_TOKEN", "t"); monkeypatch.setattr(d, "CHANNEL_ID", "1"); monkeypatch.setattr(d, "API_KEY", "k")
    monkeypatch.setattr(d, "discord", lambda m, c, **k: (200, {"id": "9"}) if c == "/users/@me" else (500, None))
    d.repondre()                                                            # pas de sys.exit(1)
