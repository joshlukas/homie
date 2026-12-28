"""Prüft das Grundgerüst: Einrichtung, Anmeldung, Sperre ohne Anmeldung, Modul-Register, Ablage.

Aufruf im Projektordner:  python -m unittest discover -s tests -v
"""
import asyncio
import secrets
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from homie import module
from homie.ablage import Ablage, AblageFehler
from homie.anmeldung import COOKIE, passwort_hashen, passwort_pruefen
from homie.config import laden
from homie.db import Datenbank
from homie.server import K_ABLAGE, K_DB, app_bauen

PW = secrets.token_urlsafe(18)  # jedes Mal neu, steht nirgends


class Web(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.einst = laden({"HOMIE_DATA": self.tmp.name, "HOMIE_DOCKER_LESEN": "0"})
        self.app = app_bauen(self.einst)
        self.c = TestClient(TestServer(self.app))
        await self.c.start_server()

    async def asyncTearDown(self):
        await self.c.close()
        self.tmp.cleanup()

    async def einrichten(self):
        r = await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW}, allow_redirects=False)
        self.assertEqual(r.status, 303)
        return r

    async def test_erster_aufruf_fuehrt_zur_einrichtung(self):
        for pfad in ("/", "/onboarding", "/m/tag", "/gibtsnicht", "/login"):
            r = await self.c.get(pfad, allow_redirects=False)
            self.assertEqual((r.status, r.headers["Location"]), (303, "/einrichten"), pfad)
        r = await self.c.get("/einrichten")
        self.assertEqual(r.status, 200)
        self.assertIn("Passwort anlegen", await r.text())

    async def test_ohne_anmeldung_keine_seite_und_keine_api(self):
        await self.einrichten()
        self.c.session.cookie_jar.clear()
        for pfad in ("/", "/onboarding", "/onboarding?beispiel=1", "/m/tag", "/gibtsnicht", "/einrichten", "/aufnahme", "/blueprint"):
            r = await self.c.get(pfad, allow_redirects=False)
            self.assertEqual((r.status, r.headers["Location"]), (303, "/login"), pfad)
        for pfad in ("/api/zustand", "/api/module", "/api/dienste", "/api/gibtsnicht"):
            r = await self.c.get(pfad, allow_redirects=False)
            self.assertEqual(r.status, 401, pfad)
            self.assertEqual(await r.json(), {"fehler": "nicht angemeldet"})
        r = await self.c.post("/logout", allow_redirects=False)
        self.assertEqual(r.status, 303)
        r = await self.c.get("/api/zustand", cookies={COOKIE: "erfunden"})
        self.assertEqual(r.status, 401)

    async def test_einrichtung_nur_einmal_und_passwortregeln(self):
        r = await self.c.post("/einrichten", data={"passwort": "kurz", "wiederholung": "kurz"})
        self.assertEqual(r.status, 400)
        r = await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW + "x"})
        self.assertEqual(r.status, 400)
        await self.einrichten()
        self.c.session.cookie_jar.clear()
        r = await self.c.post("/einrichten", data={"passwort": PW + "2", "wiederholung": PW + "2"}, allow_redirects=False)
        self.assertEqual(r.headers["Location"], "/login")
        r = await self.c.post("/login", data={"passwort": PW + "2"})
        self.assertEqual(r.status, 401)

    async def test_anmelden_onboarding_abmelden(self):
        r = await self.einrichten()
        keks = r.cookies[COOKIE]
        self.assertTrue(keks["httponly"])
        self.assertEqual(keks["samesite"], "Lax")
        r = await self.c.get("/onboarding")
        text = await r.text()
        self.assertEqual(r.status, 200)
        self.assertIn("Noch nichts gefunden", text)
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        # Menü: nur Onboarding, kein Modul ohne erfüllten Bedarf
        self.assertIn('href="/onboarding" aria-current="page"', text)
        self.assertNotIn('href="/m/', text)
        self.assertEqual((await self.c.get("/m/tag")).status, 404)
        self.assertIn("Beispielansicht", await (await self.c.get("/onboarding?beispiel=1")).text())
        z = await (await self.c.get("/api/zustand")).json()
        self.assertEqual(z["module_aktiv"], ["eingang", "blueprint", "onboarding"])
        self.assertEqual(z["erkundung"], {"docker": "aus"})
        # ein Menüband für alle Seiten: gleiche Vorlage, gleiches Aussehen, zuletzt geladen
        self.assertIn('<nav class="menue" aria-label="Hauptmenü"><a class="marke" href="/"><i></i><span>Homie</span></a>', text)
        self.assertLess(text.index("/static/homie.css"), text.index("/static/menue.css"))
        self.assertEqual((await self.c.get("/static/menue.css")).status, 200)
        self.assertNotIn(".menue", await (await self.c.get("/static/homie.css")).text())
        # das aufgeklappte Menü heißt auf jeder Seite anders als alles, was die Seite selbst gestaltet
        for datei in ("homie", "mein-tag", "dokumente", "aufnahme", "gedaechtnis"):
            self.assertNotIn("menueblatt", await (await self.c.get(f"/static/{datei}.css")).text())
        # Schriften liefert Homie selbst aus – keine Anfrage ins Internet
        self.assertIn('href="/static/schrift/schrift.css?v=', text)
        r = await self.c.get("/static/schrift/schrift.css")
        regeln = await r.text()
        self.assertEqual((r.status, regeln.count("@font-face"), "http" in regeln), (200, 12, False))
        for datei in ("inter-regular.woff2", "interdisplay-bold.woff2"):
            r = await self.c.get(f"/static/schrift/{datei}")
            self.assertEqual((r.status, (await r.read())[:4]), (200, b"wOF2"))
        # frühere Adressen (Lesezeichen, App-Symbol) führen zur heutigen Seite – auch sie nur mit Anmeldung
        for alt, neu in (("/aufnahme", "/m/aufnahme"), ("/dokumente/", "/m/dokumente"), ("/blueprint.html", "/blueprint"), ("/mein-tag", "/m/tag")):
            r = await self.c.get(alt, allow_redirects=False)
            self.assertEqual((r.status, r.headers["Location"]), (303, neu), alt)
        # Abmelden ohne Sicherheitsmarke wird abgelehnt, mit Marke klappt es
        self.assertEqual((await self.c.post("/logout", allow_redirects=False)).status, 403)
        marke = text.split('name="csrf" value="')[1].split('"')[0]
        r = await self.c.post("/logout", data={"csrf": marke}, allow_redirects=False)
        self.assertEqual((r.status, r.headers["Location"]), (303, "/login"))
        self.assertEqual((await self.c.get("/api/zustand")).status, 401)
        # Neu anmelden
        self.assertEqual((await self.c.post("/login", data={"passwort": "f" * 13})).status, 401)
        r = await self.c.post("/login", data={"passwort": PW}, allow_redirects=False)
        self.assertEqual(r.status, 303)
        self.assertEqual((await self.c.get("/api/module")).status, 200)

    async def test_fremde_seite_darf_nichts_abschicken(self):
        r = await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW}, headers={"Origin": "http://boese.example"})
        self.assertEqual(r.status, 403)

    async def test_bremse_nach_fehlversuchen(self):
        await self.einrichten()
        self.c.session.cookie_jar.clear()
        for _ in range(5):
            self.assertEqual((await self.c.post("/login", data={"passwort": "x" * 12})).status, 401)
        self.assertEqual((await self.c.post("/login", data={"passwort": PW})).status, 429)

    async def test_bremse_auch_bei_gleichzeitigen_versuchen(self):
        await self.einrichten()
        self.c.session.cookie_jar.clear()
        async def versuch():
            return (await self.c.post("/login", data={"passwort": "x" * 12})).status
        ergebnis = await asyncio.gather(*(versuch() for _ in range(40)))
        self.assertEqual((ergebnis.count(401), ergebnis.count(429)), (5, 35))

    async def test_richtiges_passwort_setzt_die_bremse_zurueck(self):
        await self.einrichten()
        for _ in range(2):
            self.c.session.cookie_jar.clear()
            for _ in range(4):
                self.assertEqual((await self.c.post("/login", data={"passwort": "x" * 12})).status, 401)
            self.assertEqual((await self.c.post("/login", data={"passwort": PW}, allow_redirects=False)).status, 303)

    async def test_cookie_wird_mit_der_sitzung_verlaengert(self):
        await self.einrichten()
        db = self.app[K_DB]
        ablauf = lambda: db.eine("SELECT ablauf FROM sitzung")["ablauf"]
        altern = lambda: db.ausfuehren("UPDATE sitzung SET zuletzt=zuletzt-7200, ablauf=ablauf-7200")
        self.assertNotIn(COOKIE, (await self.c.get("/onboarding")).cookies)              # frisch: nichts zu tun
        for pfad, status in (("/onboarding", 200), ("/", 303), ("/api/zustand", 200), ("/gibtsnicht", 404)):      # auch Weiterleitungen und Fehlerseiten
            altern()
            vorher = ablauf()
            r = await self.c.get(pfad, allow_redirects=False)
            self.assertEqual((r.status, r.cookies[COOKIE]["max-age"]), (status, str(30 * 86400)), pfad)
            self.assertGreaterEqual(ablauf(), vorher + 7200)
            self.assertNotIn(COOKIE, (await self.c.get(pfad, allow_redirects=False)).cookies)
        altern()
        vorher = ablauf()
        self.assertNotIn(COOKIE, (await self.c.get("/static/homie.css")).cookies)         # ohne Sitzungsprüfung keine Verlängerung
        self.assertEqual(ablauf(), vorher)
        marke = (await (await self.c.get("/onboarding")).text()).split('name="csrf" value="')[1].split('"')[0]
        altern()
        r = await self.c.post("/logout", data={"csrf": marke}, allow_redirects=False)     # Abmelden bleibt Abmelden
        self.assertEqual((r.cookies[COOKIE].value, r.cookies[COOKIE]["max-age"]), ("", "0"))
        self.assertEqual((await self.c.get("/api/zustand")).status, 401)

    async def test_modul_erscheint_erst_mit_dienst_und_schluessel(self):
        await self.einrichten()
        db, ablage = self.app[K_DB], self.app[K_ABLAGE]
        db.ausfuehren("INSERT INTO dienst (art, name, zustand, gefunden) VALUES ('dokumente','Archiv','gefunden',0)")
        aktiv = lambda: {s.modul.id for s in module.stand(db, ablage) if s.aktiv}
        self.assertEqual(aktiv(), {"eingang", "blueprint", "onboarding", "netzplan"})       # Netzplan braucht nur einen gefundenen Dienst
        db.ausfuehren("UPDATE dienst SET zustand='verbunden'")
        self.assertNotIn("dokumente", aktiv())                       # verbunden, aber Schlüssel fehlt
        ablage.setzen(module.schluesselname(1, "token"), "geheim-123")
        self.assertIn("dokumente", aktiv())
        text = await (await self.c.get("/onboarding")).text()
        self.assertIn('href="/m/dokumente"', text)
        self.assertEqual((await self.c.get("/m/dokumente")).status, 200)     # freigeschaltet; das Gerüst der Seite
        r = await self.c.get("/api/dokumente")                                # … aber hier gibt es kein echtes Archiv
        self.assertEqual(r.status, 502)
        self.assertIn("nicht erreichbar", (await r.json())["fehler"])
        self.assertNotIn("geheim-123", await (await self.c.get("/api/dienste")).text())



class Tagesguide(unittest.TestCase):
    """Der Guide zieht Schlüsse aus dem Schnappschuss. Geprüft wird an einem Mittwoch um 15 Uhr."""
    JETZT = None

    def guide(self, **teile):
        import datetime as dt
        from homie import guide
        jetzt = dt.datetime(2026, 11, 25, 15, 0)
        return guide.erstellen({"eintraege": [], **teile}, jetzt)

    def texte(self, g, bereich=None):
        return " | ".join(h["text"] for h in g["hinweise"] if bereich in (None, h["bereich"]))

    def test_leer_bleibt_still(self):
        g = self.guide()
        self.assertEqual((g["hinweise"], g["agenda"], g["ampeln"]), ([], [], []))

    def test_geld_schluesse(self):
        budget = {"frei": 600, "je_tag": 100, "rest_tage": 6, "ampel": "gruen", "ausgegeben": 900, "spielraum": 1500}
        g = self.guide(finanzen={"budget": budget, "prognose": {"frei": 250, "ausgaben": 1250, "giro_ende": 800, "offen_fix": 0, "posten": []},
                                 "konten": [{"art": "giro", "saldo": 900, "stand": "2026-11-24"}],
                                 "verlauf": {"ist": [100, 900], "ueblich": [80, 700, 1200]},
                                 "karte": {"kategorien": [{"name": "Essen gehen", "monat": 140, "schnitt": 90}, {"name": "Bäcker", "monat": 20, "schnitt": 30}]}})
        t = self.texte(g)
        self.assertIn("[[600 € frei]]", t)
        self.assertIn("[[200 € mehr]] ausgegeben als sonst", t)
        self.assertIn("[[Essen gehen]]", t)
        self.assertNotIn("Bäcker", t)
        self.assertEqual((g["geld"]["frei"], g["geld"]["ton"]), (600, "gut"))
        # droht der Monat nicht aufzugehen, steht das vorn – mit dem Betrag, der pro Tag noch geht
        g = self.guide(finanzen={"budget": {**budget, "frei": 120, "je_tag": 20}, "prognose": {"frei": -180, "ausgaben": 1680, "giro_ende": -40, "offen_fix": 300, "posten": []},
                                 "konten": [{"art": "giro", "saldo": 260, "stand": "2026-11-10"}]})
        self.assertEqual(g["hinweise"][0]["ton"], "kritisch")
        t = self.texte(g)
        self.assertIn("fehlen am Ende etwa 180 €", t)
        self.assertIn("[[20 € pro Tag]]", t)
        self.assertIn("ins Minus", t)
        self.assertIn("Kontodaten sind vom [[10.11.]]", t)

    def test_feste_posten_am_monatsende(self):
        import datetime as dt
        from homie import guide
        def warnung(tag, posten=31):
            f = {"budget": {"frei": 900}, "konten": [{"art": "giro", "saldo": 300}], "prognose": {"monatsende": {"frei": 900, "uebrig": 400},
                 "posten": [{"wer": "Miete", "betrag": -900, "offen": -900, "tag": posten}]}}
            return "feste Posten" in self.texte(guide.erstellen({"finanzen": f}, dt.datetime.combine(tag, dt.time(9))))
        d = dt.date
        for tag, da in ((d(2026, 12, 27), False), (d(2026, 12, 28), True), (d(2026, 12, 29), True), (d(2026, 12, 31), True),
                        (d(2026, 2, 24), False), (d(2026, 2, 25), True), (d(2026, 2, 28), True), (d(2028, 2, 29), True), (d(2026, 11, 30), True)):
            self.assertEqual(warnung(tag), da, tag)
        self.assertFalse(warnung(d(2026, 12, 29), 28))      # wirklich vorbei

    def test_laufende_mehrtaegige_termine(self):
        import datetime as dt
        from homie import guide
        def agenda(beginn, ende, ganztags=True, **mehr):
            g = guide.erstellen({"kalender": {"termine": [{"titel": "Urlaub", "beginn": beginn, "ende": ende, "ganztags": ganztags, **mehr}]}}, dt.datetime(2026, 12, 29, 15, 0))
            self.assertEqual(g["hinweise"], [])
            return [(a["tag"], a["wann"], a["zusatz"]) for a in g["agenda"]]
        heute = "2026-12-29"
        self.assertEqual(agenda("2026-12-27", "2027-01-03"), [(heute, "", "bis 2.1.")])                    # das Ende ist ausschließend
        self.assertEqual(agenda("2026-12-27", "2027-01-03", ort="Berge"), [(heute, "", "bis 2.1. · Berge")])
        self.assertEqual(agenda("2026-12-27", "2026-12-30"), [(heute, "", "bis heute")])
        self.assertEqual(agenda("2026-12-27", "2026-12-29"), [])                                           # gestern war der letzte Tag
        self.assertEqual(agenda("2026-12-28T08:00:00+01:00", "2026-12-30T00:00:00+01:00", False), [(heute, "", "bis heute")])
        self.assertEqual(agenda("2026-12-28T22:00:00+01:00", "2026-12-29T02:00:00+01:00", False), [])      # heute früh zu Ende gegangen
        self.assertEqual(agenda("2026-12-27", None), [])                                                   # ohne Ende wie bisher

    def test_training_mit_kalender_und_agenda(self):
        termin = lambda tag, uhr, titel: {"titel": titel, "beginn": f"{tag}T{uhr}:00+01:00", "ganztags": False, "ort": ""}
        g = self.guide(kalender={"termine": [termin("2026-11-26", "08:30", "Zahnarzt"), termin("2026-11-27", "18:00", "Kino"), termin("2026-12-20", "10:00", "weit weg")]},
                       gesundheit={"tage": [], "aktuell": {}, "training_alle": [{"tag": "2026-11-23"}, {"tag": "2026-11-17"}, {"tag": "2026-11-18"}, {"tag": "2026-11-20"}]},
                       eintraege=[{"id": 7, "typ": "aufgabe", "tag": "2026-11-20", "text": "Steuer abgeben", "daten": {"faellig": "2026-11-23"}},
                                  {"id": 8, "typ": "aufgabe", "tag": "2026-11-20", "text": "abgehakt", "daten": {"faellig": "2026-11-23", "erledigt": "2026-11-24"}},
                                  {"id": 9, "typ": "aufgabe", "tag": "2026-11-20", "text": "verworfen", "daten": {"faellig": "2026-11-26", "verworfen": "2026-11-24"}},
                                  {"typ": "aufgabe", "tag": "2026-10-01", "text": "uralt", "daten": {"faellig": "2026-10-02"}},
                                  {"typ": "termin", "tag": "2026-11-24", "text": "Friseur", "daten": {"datum": "2026-11-28", "uhrzeit": "11:00"}}])
        t = self.texte(g)
        self.assertIn("Noch [[2 Trainings]] bis Sonntag", t)
        self.assertIn("Im Kalender frei sind [[heute, Samstag und Sonntag]]", t)      # Donnerstag und Freitag haben Termine
        self.assertIn("Morgen geht es früh los: [[08:30 Zahnarzt]]", t)
        self.assertIn("[[1 Aufgabe ist überfällig]]: Steuer abgeben", t)
        self.assertIn("noch nicht im Kalender: [[Friseur (Samstag)]]", t)
        self.assertEqual(g["hinweise"][0]["ton"], "kritisch")
        self.assertEqual([(a["tag"], a["titel"]) for a in g["agenda"]],
                         [("2026-11-25", "Steuer abgeben"), ("2026-11-26", "Zahnarzt"), ("2026-11-27", "Kino"), ("2026-11-28", "Friseur")])
        # die überfällige Aufgabe lässt sich abhaken oder verwerfen; Abgehaktes und Verworfenes taucht nicht mehr auf
        self.assertEqual(g["aufgaben_fragen"], [{"id": "7", "titel": "Steuer abgeben", "faellig": "2026-11-23"}])
        self.assertEqual(g["agenda"][0]["id"], "7")
        # Ziel erreicht: die Serie der Wochen zählt mit
        g = self.guide(gesundheit={"tage": [], "aktuell": {}, "training_alle": [{"tag": t} for t in ("2026-11-23", "2026-11-24", "2026-11-25", "2026-11-17", "2026-11-18", "2026-11-20", "2026-11-10")]})
        self.assertIn("Wochenziel erreicht: [[3 Trainings]] – die 2. Woche in Folge.", self.texte(g))

    def test_schlaf_und_schritte(self):
        import datetime as dt
        tage = [{"tag": (dt.date(2026, 11, 25) - dt.timedelta(days=i)).isoformat(), "schritte": 8000 if i < 8 else 5000, "schlaf_min": 450} for i in range(1, 15)]
        g = self.guide(gesundheit={"tage": tage + [{"tag": "2026-11-25", "schlaf_min": 330}], "aktuell": {"schritte": {"wert": 1500}}, "training_alle": []})
        t = self.texte(g)
        self.assertIn("Letzte Nacht [[5 h 30]] Schlaf, das sind 2 h 00 weniger", t)
        self.assertIn("[[3.000 Schritte mehr]] pro Tag gegangen als in der Woche davor", t)
        self.assertIn("werden es etwa [[2.800 Schritte]]", t)            # 15 Uhr: gut die Hälfte des wachen Tages ist um
        # zu wenige Nächte zum Vergleichen: keine Aussage über „weniger als sonst“
        g = self.guide(gesundheit={"tage": [{"tag": "2026-11-25", "schlaf_min": 330}, {"tag": "2026-11-24", "schlaf_min": 480}], "aktuell": {}, "training_alle": []})
        self.assertNotIn("weniger als dein Schnitt", self.texte(g))

    def test_kaputte_quelle_reisst_nichts_mit(self):
        g = self.guide(finanzen={"budget": "kaputt"}, gesundheit={"tage": [{"kein": "tag"}], "training_alle": "x"}, kalender={"termine": [{"beginn": None}]}, cospend={"saldo": 5})
        self.assertIsInstance(g["hinweise"], list)


class BildDesTages(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bilder = Path(self.tmp.name) / "bilder"
        self.bilder.mkdir()
        self.einst = laden({"HOMIE_DATA": str(Path(self.tmp.name) / "daten"), "HOMIE_DOCKER_LESEN": "0", "HOMIE_BILDER": str(self.bilder)})
        self.c = TestClient(TestServer(app_bauen(self.einst)))
        await self.c.start_server()

    async def asyncTearDown(self):
        await self.c.close()
        self.tmp.cleanup()

    async def test_bild_nur_angemeldet_und_nur_bilder(self):
        self.assertEqual((await self.c.get("/api/bild-des-tages", allow_redirects=False)).status, 401)
        r = await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW}, allow_redirects=False)
        self.assertEqual(r.status, 303)
        # leerer Ordner: kein Bild, die Seite bekommt eine leere Marke
        self.assertEqual((await self.c.get("/api/bild-des-tages")).status, 404)
        self.assertEqual((await (await self.c.get("/api/tag?tage=1")).json())["bild"], "")
        # was kein Bild ist oder versteckt liegt, zählt nicht
        (self.bilder / "seite.html").write_text("<script>1</script>")
        (self.bilder / "zeichnung.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
        (self.bilder / ".versteckt.jpg").write_bytes(b"x")
        (self.bilder / "leer.png").write_bytes(b"")
        self.assertEqual((await self.c.get("/api/bild-des-tages")).status, 404)
        (self.bilder / "urlaub").mkdir()
        (self.bilder / "urlaub" / "Strand.JPG").write_bytes(b"\xff\xd8\xff\xe0bild")
        r = await self.c.get("/api/bild-des-tages")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers["Content-Type"], "image/jpeg")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(await r.read(), b"\xff\xd8\xff\xe0bild")
        self.assertRegex((await (await self.c.get("/api/tag?tage=1")).json())["bild"], "^[0-9a-f]{16}$")

    async def test_ausschnitt_nach_gesichtern(self):
        import datetime as dt
        import json
        from unittest import mock

        from aiohttp import web
        from homie import bildtag
        from homie.server import K_DB
        k = lambda x1, y1, x2, y2: {"boundingBox": {"x1": x1, "y1": y1, "x2": x2, "y2": y2}, "score": 0.9}
        gefragt, antwort = [], {"imageWidth": 200, "imageHeight": 100, "facial-recognition": [k(20, 10, 60, 60), k(100, 20, 140, 60), k(190, 90, 195, 95)]}

        async def predict(r):
            f = await r.post()
            gefragt.append((json.loads(f["entries"])["facial-recognition"]["detection"]["modelName"], f["image"].file.read()))
            return web.json_response(antwort)
        app = web.Application()
        image = ["ghcr.io/immich-app/immich-machine-learning:v4"]
        app.add_routes([web.post("/predict", predict), web.get("/containers/json", lambda r: web.json_response(
            [{"Image": "x", "State": "running"}, {"Image": image[0], "State": "running", "NetworkSettings": {"Networks": {"n": {"IPAddress": "127.0.0.1"}}}}]))])
        s = TestServer(app, host="127.0.0.1")
        await s.start_server()
        self.addAsyncCleanup(s.close)
        bild, docker = self.bilder / "a.jpg", f"http://127.0.0.1:{s.port}"
        bild.write_bytes(b"\xff\xd8\xff\xe0\0\x04ab\xff\xda")
        with mock.patch.object(bildtag, "ML_PORT", s.port):
            # beide großen Gesichter zählen, das winzige im Hintergrund nicht
            self.assertEqual(await bildtag.gesichter(docker, bild), [0.1, 0.1, 0.7, 0.6])
            self.assertEqual(gefragt, [("buffalo_l", bild.read_bytes())])
            antwort["facial-recognition"] = []
            self.assertEqual(await bildtag.gesichter(docker, bild), [])
            antwort.clear()                                                    # unerwartete Antwort: später noch einmal, kein Absturz
            self.assertIsNone(await bildtag.gesichter(docker, bild))
            gefragt.clear()
            image[0] = "anderes"
            self.assertIsNone(await bildtag.gesichter(docker, bild))
            for art, orient in ((b"II*\0\x08\0\0\0\x01\0", b"\x12\x01\x03\0\x01\0\0\0\x06\0\0\0"), (b"MM\0*\0\0\0\x08\0\x01", b"\x01\x12\0\x03\0\0\0\x01\0\x06\0\0")):
                exif = b"Exif\0\0" + art + orient
                bild.write_bytes(b"\xff\xd8\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + b"\xff\xda")
                self.assertEqual(await bildtag.gesichter(docker, bild), [])      # gedrehtes Foto: nicht mit falschen Koordinaten ausrichten
            for kaputt in (b"", b"\xff\xd8", b"\xff\xd8\xff\xe1\0\0", b"\xff\xd8\xff\xe1\xff\xffExif\0\0II"):
                self.assertFalse(bildtag._gedreht(kaputt))
            self.assertEqual(gefragt, [])
        await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW}, allow_redirects=False)
        self.assertIsNone((await (await self.c.get("/api/tag")).json())["bildfokus"])
        self.c.server.app[K_DB].ausfuehren("INSERT INTO merk (name, wert) VALUES (?, '[0.1, 0.2, 0.3, 0.4]')", (bildtag.schluessel(bild),))
        self.assertEqual((await (await self.c.get("/api/tag")).json())["bildfokus"], [0.1, 0.2, 0.3, 0.4])

    def test_jeden_tag_ein_anderes_bis_alle_dran_waren(self):
        import datetime as dt
        from homie import bildtag
        for i in range(7):
            (self.bilder / f"b{i}.png").write_bytes(b"p")
        start = dt.date(2026, 11, 24)
        start -= dt.timedelta(days=start.toordinal() % 7)          # Beginn einer Runde
        runde = [bildtag.heute(self.bilder, start + dt.timedelta(days=i)).name for i in range(7)]
        self.assertEqual(len(set(runde)), 7)
        self.assertEqual(bildtag.heute(self.bilder, start).name, runde[0])   # am selben Tag immer dasselbe
        self.assertIsNone(bildtag.heute(self.bilder / "gibtsnicht", start))


class Bausteine(unittest.TestCase):
    def test_passwort_hash(self):
        h = passwort_hashen(PW)
        self.assertTrue(h.startswith("scrypt$"))
        self.assertNotIn(PW, h)
        self.assertTrue(passwort_pruefen(PW, h))
        self.assertFalse(passwort_pruefen(PW + "x", h))
        self.assertNotEqual(h, passwort_hashen(PW))

    def test_ablage_verschluesselt(self):
        with tempfile.TemporaryDirectory() as t:
            daten = Path(t)
            db = Datenbank(daten / "homie.sqlite")
            a = Ablage(db, daten)
            a.setzen("dienst:1:token", "streng-geheim-äöü")
            self.assertEqual(a.lesen("dienst:1:token"), "streng-geheim-äöü")
            self.assertEqual(a.namen(), ["dienst:1:token"])
            self.assertEqual((daten / "hauptschluessel.key").stat().st_mode & 0o777, 0o600)
            db.ausfuehren("PRAGMA wal_checkpoint(TRUNCATE)")
            for datei in daten.iterdir():
                self.assertNotIn(b"streng-geheim", datei.read_bytes(), datei.name)
            # anderer Hauptschlüssel → lässt sich nicht öffnen
            with self.assertRaises(AblageFehler):
                Ablage(db, daten, von_aussen="anderer").lesen("dienst:1:token")
            # Eintrag unter anderem Namen unterschieben → fällt auf
            db.ausfuehren("UPDATE ablage SET name='dienst:2:token'")
            with self.assertRaises(AblageFehler):
                a.lesen("dienst:2:token")
            a.loeschen("dienst:2:token")
            self.assertFalse(a.hat("dienst:2:token"))
            db.schliessen()


if __name__ == "__main__":
    unittest.main()
