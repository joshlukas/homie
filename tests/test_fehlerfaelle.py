"""Sonderfälle, die früher zu Fehlern führten (Durchsicht vom 27.11.2026).

Aufruf im Projektordner:  python -m unittest discover -s tests -v
"""
import asyncio
import datetime as dt
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from homie import assistent, config, server, yamtrack
from homie.tag import zone


class YamtrackDatum(unittest.TestCase):
    def test_heute_gilt_nach_der_uhr_der_installation(self):
        # Kurz nach Mitternacht in Berlin ist es in UTC noch gestern; der heutige Tag darf trotzdem nicht „Zukunft“ sein.
        heute = dt.datetime.now(zone()).date().isoformat()
        auftrag, fehler = yamtrack.pruefen({"aktion": "verbuchen", "art": "film", "media_id": "603", "datum": heute})
        self.assertEqual(fehler, "")
        self.assertEqual(auftrag["datum"], heute)
        morgen = (dt.datetime.now(zone()).date() + dt.timedelta(days=1)).isoformat()
        self.assertIsNone(yamtrack.pruefen({"aktion": "verbuchen", "art": "film", "media_id": "603", "datum": morgen})[0])
        # Eine Installation weit östlich: dort ist oft schon „morgen“, während die Uhr des Containers noch heute zeigt.
        osten = dt.timezone(dt.timedelta(hours=14))
        with mock.patch.object(yamtrack, "zone", return_value=osten):
            dort = dt.datetime.now(osten).date().isoformat()
            self.assertEqual(yamtrack.pruefen({"aktion": "verbuchen", "art": "film", "media_id": "603", "datum": dort})[1], "")

    def test_kennung_nur_aus_ziffern_0_bis_9(self):
        for falsch in ("²", "12a", "", "1" * 13):
            self.assertIsNone(yamtrack.pruefen({"aktion": "verbuchen", "art": "film", "media_id": falsch})[0], falsch)

    def test_bewertung(self):
        film = {"aktion": "verbuchen", "art": "film", "media_id": "603"}
        self.assertNotIn("bewertung", yamtrack.pruefen(film)[0])
        for note, soll in ((7.8, 7.8), (0, 0.0), (10, 10.0), (6.25, 6.2)):
            self.assertEqual(yamtrack.pruefen({**film, "bewertung": note})[0]["bewertung"], soll)
        for falsch in (-1, 10.5, "7,8", True, [7], float("nan")):
            self.assertIsNone(yamtrack.pruefen({**film, "bewertung": falsch})[0], falsch)
        serie = {"aktion": "verbuchen", "art": "serie", "media_id": "603", "folgen": [[1, 1]]}
        self.assertEqual(yamtrack.pruefen(serie)[1], "")
        self.assertIsNone(yamtrack.pruefen({**serie, "bewertung": 7.8})[0])

    def test_programm_im_container_ist_gueltig(self):
        compile(yamtrack.IM_CONTAINER, "im_container", "exec")
        self.assertIn("import events.tasks", yamtrack.IM_CONTAINER)


class ProxyAdresse(unittest.TestCase):
    def anfrage(self, fern, xff, proxy=""):
        einst = SimpleNamespace(proxys=config._proxys(proxy))
        return SimpleNamespace(remote=fern, headers={"X-Forwarded-For": xff} if xff else {}, app={server.K_EINST: einst})

    def test_ohne_proxy_wird_der_kopfzeile_nicht_geglaubt(self):
        self.assertEqual(server._adresse(self.anfrage("192.0.2.7", "198.51.100.1")), "192.0.2.7")

    def test_vom_proxy_zaehlt_der_letzte_eintrag(self):
        r = self.anfrage("192.0.2.7", "203.0.113.9, 198.51.100.1", proxy="192.0.2.0/24")
        self.assertEqual(server._adresse(r), "198.51.100.1")

    def test_fremde_quelle_und_unsinn_bleiben_bei_der_eigenen_adresse(self):
        self.assertEqual(server._adresse(self.anfrage("198.51.100.5", "203.0.113.9", proxy="192.0.2.0/24")), "198.51.100.5")
        self.assertEqual(server._adresse(self.anfrage("192.0.2.7", "kein-ip", proxy="192.0.2.0/24")), "192.0.2.7")
        self.assertEqual(config._proxys("falsch, 192.0.2.1"), config._proxys("192.0.2.1"))


class AssistentAntworten(unittest.TestCase):
    def test_finanzen_mit_leeren_monatswerten(self):
        roh = {"bilanz": {"2026-10": {"ein": None, "aus": -812, "netto": None}, "2026-11": {"ein": 2400, "aus": None}, "kaputt": None},
               "abos": [{"wer": "Dienst", "je_monat": None}, {"wer": "Jahresdienst", "je_monat": 7.49, "betrag": 89.9, "takt": "jahr", "neben": "Zusatz"},
                        {"wer": "Quartalsdienst", "betrag": 25, "takt": "vierteljahr"}, {"wer": "Sportclub", "betrag": 9.5, "takt": "woche"}], "budget": {}}
        with mock.patch.object(assistent, "_holen", mock.AsyncMock(return_value=roh)), \
                mock.patch.object(assistent, "geteilt", mock.AsyncMock(return_value=None)):
            daten = asyncio.run(assistent.finanzen("http://x", "t"))
        self.assertEqual([m["name"] for m in daten["monate"]], ["Okt", "Nov"])
        self.assertEqual(daten["monate"][0]["anteil_aus"], 33)
        self.assertEqual(daten["abos"][0]["betrag"], "–")
        self.assertEqual((daten["abos"][0]["takt"], daten["abos"][1]), ("Monat", {"wer": "Jahresdienst", "betrag": "89,90 €", "takt": "Jahr", "neben": "Zusatz"}))
        self.assertEqual(daten["abos"][2], {"wer": "Quartalsdienst", "betrag": "25,00 €", "takt": "Vierteljahr", "neben": ""})
        self.assertEqual((daten["abos"][3]["betrag"], daten["abos"][3]["takt"]), ("9,50 €", "Woche"))

    def test_antwort_ohne_objekt(self):
        self.assertEqual(assistent._objekt(None), {})
        self.assertEqual(assistent._objekt([1, 2]), {})
        self.assertEqual(assistent._objekt({"ok": True}), {"ok": True})


class Netzplan(unittest.TestCase):
    def test_sortierung_uebersteht_ungewoehnliche_adressen(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = server.app_bauen(config.laden({"HOMIE_DATA": tmp, "HOMIE_DOCKER_LESEN": "0"}))
            for ip in ("192.0.2.10", "192.0.2.2", "2001:db8::1", "unbekannt"):
                app[server.K_DB].ausfuehren("INSERT INTO geraet (ip, gesehen) VALUES (?, 0)", (ip,))
            self.assertEqual([g["ip"] for g in server._netzplan(app)["geraete"]], ["192.0.2.2", "192.0.2.10", "2001:db8::1", "unbekannt"])
            app[server.K_DB].schliessen()


if __name__ == "__main__":
    unittest.main()


ME = {"giro": 2480.0, "giro_stand": "2026-12-02", "karte": 612.4, "karte_stand": "2026-12-02",
      "noch_ab": [{"wer": "Fitness", "betrag": 55.0, "tag": None}, {"wer": "Funknetz - eine Marke der Beispiel AG", "betrag": 12.0, "tag": 14},
                  {"wer": "Haushalt", "betrag": 760.0, "tag": 27}],
      "noch_rein": [{"wer": "Eltern", "betrag": 120.0, "tag": 5}],
      "frei": 1160.6, "ueblich_rest": 800.0, "rest_tage": 29, "grundlage_monate": 6, "uebrig": 360.6}


class FreiBisMonatsende(unittest.TestCase):
    def test_rechnung_zeile_fuer_zeile(self):
        m = assistent._monatsende({"monatsende": ME}, dt.date(2026, 12, 2))
        self.assertEqual([(z["text"], z["betrag"]) for z in m["zeilen"]],
                         [("Girokonto heute", "2.480,00 €"), ("Kreditkarte", "− 612,40 €"), ("Fitness", "− 55,00 €"),
                          ("Funknetz", "− 12,00 €"), ("Haushalt", "− 760,00 €"), ("Eltern", "+ 120,00 €")])
        self.assertEqual(m["zeilen"][2]["neben"], "kommt noch, über den Monat verteilt")
        self.assertEqual(m["zeilen"][3]["neben"], "kommt noch, meist am 14.")
        self.assertEqual((m["frei"], m["uebrig"], m["uebrig_minus"]), ("1.161 €", "361 €", False))
        self.assertIsNone(assistent._monatsende({"giro_ende": 5}))      # ältere Lieferung: dann gibt es die Rechnung nicht

    def test_was_seit_dem_kontostand_ueblich_war_kommt_nicht_noch(self):
        # Kontostand vom 2., heute der 7.: Der Eingang vom 5. ist wohl längst da, steht nur noch nicht im Kontostand. Er zählt mit, heißt aber anders.
        m = assistent._monatsende({"monatsende": ME}, dt.date(2026, 12, 7))
        self.assertEqual([g["text"] for g in m["gruppen"]], ["Girokonto", "Kreditkarte", "Geht noch weg (3)", "Eingang seit 2.12. (1)"])
        self.assertEqual(m["zeilen"][-1]["neben"], "üblich am 5., im Kontostand vom 2.12. noch nicht enthalten")
        self.assertEqual(m["frei"], "1.161 €")
        spaeter = {**ME, "giro_stand": "2026-12-06"}                  # Kontostand ist jünger und der Eingang fehlt wirklich noch
        self.assertEqual(assistent._monatsende({"monatsende": spaeter}, dt.date(2026, 12, 7))["gruppen"][-1]["text"], "Kommt noch rein (1)")

    def test_seite_zeigt_die_rechnung(self):
        import jinja2
        from homie.config import PAKET
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(PAKET / "templates"), autoescape=True)
        daten = {"monatsende": assistent._monatsende({"monatsende": ME}, dt.date(2026, 12, 2)), "budget": None, "konten": [], "monate": [], "letzte": [],
                 "offen": [{"wer": "Haushalt", "betrag": "760 €", "tag": 27}], "abos": [], "geteilt": None, "vorschlaege": [], "hinweis": ""}
        html = env.get_template("finanzen.html").render(daten=daten, fehler="", meldung="", csrf="x", version="t", pfad="/m/finanzen", menue=[],
                                                        eigene_seiten=[])
        for erwartet in ("Frei bis Monatsende", "1.161 €", "39 € pro Tag", "Girokonto", "2.480 €", "Kreditkarte", "− 612,40 €", "Geht noch weg (3)", "− 827 €",
                         "Kommt noch rein (1)", "+ 120 €", "bleiben am Ende etwa 361\u00a0€ übrig", "auch Sparen"):
            self.assertIn(erwartet, html)
        self.assertNotIn("Kommt diesen Monat noch", html)      # steht schon in der Rechnung

    def test_tagesguide_nennt_frei_und_uebrig(self):
        from homie import guide
        d = {"finanzen": {"budget": {"frei": 2025.0, "je_tag": 70, "rest_tage": 30, "ampel": "gruen"}, "prognose": {"monatsende": ME, "posten": []}}}
        g = guide.erstellen(d, dt.datetime(2026, 12, 2, 9, 0, tzinfo=zone()))
        geld = [h["text"] for h in g["hinweise"] if h["bereich"] == "Geld"]
        self.assertTrue(any("1.161 € frei" in t and "361 € übrig" in t for t in geld), geld)
        # „Heute“: die eine Zahl, je Tag mit heute (29 Tage + heute); ist alles gut, gibt es keine Warnung
        self.assertEqual((g["geld"]["frei"], round(g["geld"]["je_tag"], 2), g["geld"]["ton"], g["wichtig"]), (1160.6, 38.69, "gut", []))
        knapp = {**ME, "uebrig": -300.0}
        d["finanzen"]["prognose"]["monatsende"] = knapp
        g = guide.erstellen(d, dt.datetime(2026, 12, 2, 9, 0, tzinfo=zone()))
        self.assertTrue(any("fehlen am Ende etwa 300 €" in h["text"] for h in g["hinweise"]))
        self.assertEqual([h["ton"] for h in g["wichtig"]], ["kritisch"])


class Muellabfuhr(unittest.TestCase):
    T = staticmethod(lambda tag, titel, **mehr: {"titel": titel, "ganztags": True, "beginn": f"2027-03-{tag}", "ende": f"2027-03-{tag + 1}", "ort": "", "abfall": True, **mehr})

    def agenda(self, tag, *termine):
        from homie import guide
        g = guide.erstellen({"kalender": {"termine": list(termine)}}, dt.datetime(2027, 3, tag, 18, 0, tzinfo=zone()))
        return [(a["tag"][-2:], a["titel"], a["zusatz"]) for a in g["agenda"]]

    def test_am_vortag_oben_und_mehrere_in_einer_zeile(self):
        T = self.T
        alle = (T(23, "Gelber Sack"), T(23, "Papiertonne"), T(24, "Restmülltonne"), T(23, "Sperrmüllanmeldung"),
                {"titel": "Zahnarzt", "ganztags": False, "beginn": "2027-03-22T19:00:00+01:00", "ende": "2027-03-22T20:00:00+01:00", "ort": ""})
        self.assertEqual(self.agenda(22, *alle), [("22", "Gelber Sack und Papiertonne rausstellen", "Abholung morgen"), ("22", "Zahnarzt", ""),
                                                  ("23", "Sperrmüllanmeldung", ""), ("24", "Restmülltonne", "Abholung")])
        self.assertEqual(self.agenda(23, *alle[:3])[:2], [("23", "Gelber Sack und Papiertonne", "Abholung"), ("23", "Restmülltonne rausstellen", "Abholung morgen")])

    def test_nur_aus_dem_abfallkalender(self):
        self.assertEqual(self.agenda(22, self.T(23, "Schlafsack kaufen", abfall=False)), [("23", "Schlafsack kaufen", "")])

    def test_drei_tonnen_doppelte_und_ohne_titel(self):
        T = self.T
        self.assertEqual(self.agenda(22, T(23, "Biotonne"), T(23, "Biotonne"), T(23, "Papiertonne"), T(23, "Restmülltonne"), T(25, None)),
                         [("22", "Biotonne, Papiertonne und Restmülltonne rausstellen", "Abholung morgen"), ("25", "(ohne Titel)", "")])


class KartenAbrechnung(unittest.TestCase):
    def test_nur_faellige_abrechnung_und_kaeufe_dieses_monats(self):
        me = {**ME, "karte_abrechnung": {"jetzt": 400.0, "tag": 8, "monat": 21.5, "naechster": 190.9, "bezahlt": False}}
        z = assistent._monatsende({"monatsende": me})["zeilen"]
        self.assertEqual([(x["text"], x["betrag"]) for x in z[1:3]],
                         [("Kreditkarte, Abrechnung", "− 400,00 €"), ("Kreditkarte, Käufe diesen Monat", "− 21,50 €")])
        self.assertEqual(z[1]["neben"], "wird meist am 8. abgebucht")
        self.assertNotIn("190,90", str(z))      # Vormonats-Käufe, die erst nächsten Monat abgehen, zählen hier nicht
        bezahlt = {**ME, "karte_abrechnung": {"jetzt": 0.0, "tag": 8, "monat": 21.5, "naechster": 0.0, "bezahlt": True}}
        self.assertEqual([x["text"] for x in assistent._monatsende({"monatsende": bezahlt})["zeilen"]][1:2], ["Kreditkarte, Käufe diesen Monat"])


class EingesprocheneTermine(unittest.TestCase):
    def guide(self, **d):
        from homie import guide
        e = {"id": 12, "typ": "termin", "tag": "2026-12-01", "text": "Friseur", "daten": {"datum": "2026-12-09", "uhrzeit": "11:00"}}
        return guide.erstellen({"eintraege": [e], "kalender": {"termine": []}, **d}, dt.datetime(2026, 12, 7, 9, 0, tzinfo=zone()))

    def test_frage_bis_er_im_kalender_steht_oder_abgehakt_ist(self):
        g = self.guide()
        self.assertEqual(g["termin_fragen"], [{"id": "12", "titel": "Friseur", "datum": "2026-12-09", "uhrzeit": "11:00"}])
        self.assertEqual((g["wichtig"], [a["art"] for a in g["agenda"]]), ([], ["vorschlag"]))
        # abgehakt: keine Frage mehr, steht aber weiter unter „Als Nächstes“
        g = self.guide(termine_erledigt=["12"])
        self.assertEqual((g["termin_fragen"], [(a["titel"], a["zusatz"]) for a in g["agenda"]]), ([], [("Friseur", "")]))
        # im Kalender: nur der Kalendereintrag bleibt
        g = self.guide(kalender={"termine": [{"titel": "Termin beim Friseur", "beginn": "2026-12-09T11:00:00+01:00"}]})
        self.assertEqual((g["termin_fragen"], [a["art"] for a in g["agenda"]]), ([], ["termin"]))
