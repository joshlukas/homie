"""Aufgabenliste in Home Assistant: lesen, abhaken, verwerfen, anlegen, eingesprochene Aufgaben, Ausfälle, nichts doppelt."""
import asyncio
import datetime as dt
import secrets
import tempfile
import time
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from homie import guide, meintag, module
from homie.aufgaben import AufgabenFehler
from homie.config import laden
from homie.server import K_ABLAGE, K_AUFGABEN, K_DB, app_bauen

GUT, NOTIZ = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
PW = secrets.token_urlsafe(18)
M = lambda: secrets.token_hex(16)


class FalschesHA:
    """Verhält sich wie Home Assistant 2026.12: fehlende Liste → Eintragen meldet trotzdem 200, Lesen 500."""

    def __init__(self):
        self.punkte, self.weg, self.gesperrt, self.stoerung, self.verschluckt, self.befehle = [], False, False, False, False, []

    async def dienst(self, r):
        was, d = r.match_info["was"], await r.json()
        self.befehle.append((was, d))
        if self.stoerung:
            return web.Response(status=503)
        if self.gesperrt or r.headers.get("Authorization") != f"Bearer {GUT}":
            return web.Response(status=401)
        if was == "get_items":
            if self.weg:
                return web.json_response({"message": "Service call requested response data but did not match any entities"}, status=500)
            return web.json_response({"changed_states": [], "service_response": {d["entity_id"]: {"items": [p for p in self.punkte if p["status"] in d.get("status", ["needs_action", "completed"])]}}})
        if was == "add_item" and not self.weg:
            if d["item"] == "abgelehnt":
                return web.json_response({"message": "ungültig"}, status=400)
            self.punkte.append({"uid": M(), "summary": d["item"], "status": "needs_action", "description": d["description"], **({"due": d["due_date"]} if "due_date" in d else {})})
            if self.verschluckt:        # eingetragen, aber die Antwort geht verloren
                self.verschluckt = False
                r.transport.close()
        if was == "update_item":
            p = next((p for p in self.punkte if d["item"] in (p["uid"], p["summary"])), None)
            if p is None:
                return web.json_response({"message": "nicht gefunden"}, status=400)
            p.update({k: v for k, v in d.items() if k in ("status", "description")})
        return web.json_response([])

    async def zustand(self, r):
        return web.Response(status=404) if self.weg else web.json_response({"state": str(len(self.punkte))})

    def app(self):
        a = web.Application()
        a.add_routes([web.post("/api/services/todo/{was}", self.dienst), web.get("/api/states/{e}", self.zustand),
                      web.get("/api/states", lambda r: web.json_response([])), web.get("/api/calendars", lambda r: web.json_response([]))])
        return a


class Aufgabenliste(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        meintag._merker.clear()
        self.ha = FalschesHA()
        self.has = TestServer(self.ha.app(), host="127.0.0.1")
        await self.has.start_server()
        self.tmp = tempfile.TemporaryDirectory()
        self.app = app_bauen(laden({"HOMIE_DATA": self.tmp.name, "HOMIE_DOCKER_LESEN": "0"}), erkundung_ziele=[])
        self.c = TestClient(TestServer(self.app))
        await self.c.start_server()
        await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW}, allow_redirects=False)
        self.csrf = (await (await self.c.get("/onboarding")).text()).split('name="csrf" value="')[1].split('"')[0]
        self.verbinden("homeassistant", f"http://127.0.0.1:{self.has.port}", GUT)
        self.verbinden("assistent", "http://127.0.0.1:9", NOTIZ)

    async def asyncTearDown(self):
        await self.c.close()
        await self.has.close()
        self.tmp.cleanup()

    def verbinden(self, art, adresse, token):
        nr = self.app[K_DB].ausfuehren("INSERT INTO dienst (art,name,adresse,zustand,gefunden,details) VALUES (?,?,?,'verbunden',?,'{}')", (art, art, adresse, int(time.time()))).lastrowid
        self.app[K_ABLAGE].setzen(module.schluesselname(nr, "token"), token)

    async def neu(self, text, faellig="", marke=None):
        r = await self.c.post("/api/tag/aufgabe", json={"text": text, "faellig": faellig, "marke": marke or M()}, headers={"X-Homie-CSRF": self.csrf})
        return r.status, await r.json()

    async def notiz(self, aufgaben, kennung=None, aufnahme="Aufnahme_1.webm", ausweis=NOTIZ):
        r = await self.c.post("/api/aufgaben", json={"aufnahme": aufnahme, "kennung": kennung or M(), "aufgaben": aufgaben}, headers={"Authorization": f"Bearer {ausweis}"})
        return r.status, await r.json()

    async def entscheid(self, kennung, annehmen):
        return await (await self.c.post("/api/tag/entscheid/aufgabe", json={"id": kennung, "annehmen": annehmen}, headers={"X-Homie-CSRF": self.csrf})).json()

    async def heute(self):
        return await (await self.c.get("/api/tag")).json()

    def texte(self):
        return [p["summary"] for p in self.ha.punkte]

    async def test_anlegen_lesen_abhaken_verwerfen(self):
        gestern = (dt.date.today() - dt.timedelta(days=20)).isoformat()
        self.assertEqual(await self.neu("Lampe tauschen"), (200, {"ok": True, "wartet": 0}))
        self.assertEqual(await self.neu("Steuer abgeben", gestern), (200, {"ok": True, "wartet": 0}))
        d = await self.heute()
        g = d["guide"]
        self.assertEqual([(a["titel"], a["zusatz"]) for a in g["agenda"]][1:], [("Lampe tauschen", "ohne Datum")])
        self.assertIn("überfällig", g["agenda"][0]["zusatz"])                  # auch nach drei Wochen verschwindet nichts still
        frage = g["aufgaben_fragen"][0]
        self.assertEqual((frage["titel"], frage["id"]), ("Steuer abgeben", "ha:" + self.ha.punkte[1]["uid"]))
        self.assertEqual(await self.entscheid(frage["id"], False), {"ok": True})
        self.assertEqual(await self.entscheid("ha:" + self.ha.punkte[0]["uid"], True), {"ok": True})
        self.assertEqual(await self.entscheid("ha:" + self.ha.punkte[0]["uid"], False), {"ok": True})     # zweimal gedrückt ändert nichts mehr
        self.assertEqual([p["status"] for p in self.ha.punkte], ["completed", "completed"])
        self.assertNotIn("Verworfen", self.ha.punkte[0]["description"])
        self.assertRegex(self.ha.punkte[1]["description"], r"^In Homie angelegt am .+ · #[0-9a-f]{12} · Verworfen am \d\d\.\d\d\.\d{4}$")
        self.assertNotIn("remove_item", [b[0] for b in self.ha.befehle])
        self.assertEqual((await self.heute())["guide"]["agenda"], [])
        self.assertIn("nicht mehr", (await self.entscheid("ha:gibt-es-nicht", True))["fehler"])

    async def test_nichts_doppelt(self):
        m = M()
        await asyncio.gather(*[self.neu("Müll", marke=m) for _ in range(5)])
        self.assertEqual(self.texte(), ["Müll"])
        self.ha.punkte[0]["status"] = "completed"              # schon erledigt: ein später Nachzügler legt nichts neu an
        self.app[K_DB].ausfuehren("UPDATE aufgabe SET uebertragen=0")
        await self.app[K_AUFGABEN].uebertragen()
        self.assertEqual(self.texte(), ["Müll"])
        await self.neu("Müll")                                 # bewusst noch einmal angelegt: das ist eine neue Aufgabe
        self.assertEqual(self.texte(), ["Müll", "Müll"])
        self.ha.verschluckt = True                             # Antwort verloren: wartet, aber steht nicht zweimal da
        self.assertEqual((await self.neu("Post"))[1]["wartet"], 1)
        self.assertEqual(self.app[K_DB].alle("SELECT text FROM aufgabe WHERE text NOT IN ('', 'Post')"), [])     # Übertragenes: Wortlaut entfernt
        await self.app[K_AUFGABEN].uebertragen()
        self.assertEqual((self.texte().count("Post"), self.app[K_AUFGABEN].wartend()), (1, []))

    async def test_nachzuegler_in_home_assistant(self):
        """Home Assistant führt einen abgebrochenen Auftrag zu Ende: Bis dahin wird nicht noch einmal gesendet."""
        liste, echt, spaet = self.app[K_AUFGABEN], self.app[K_AUFGABEN]._befehl, []

        async def langsam(s, basis, name, daten):
            if name == "add_item" and not spaet:
                spaet.append(daten)
                raise AufgabenFehler("Home Assistant ist gerade nicht erreichbar.")
            return await echt(s, basis, name, daten)
        liste._befehl = langsam
        await self.neu("Arzt")
        await self.neu("Post")
        await liste.uebertragen()
        self.assertEqual((self.texte(), liste.wartend()[0]["fehler"]), (["Post"], "Home Assistant ist gerade nicht erreichbar."))
        self.ha.punkte.append({"uid": "spät", "summary": "Arzt", "status": "needs_action", "description": spaet[0]["description"]})
        await liste.uebertragen()
        self.assertEqual((self.texte(), liste.wartend()), (["Post", "Arzt"], []))
        spaet.clear()                                          # kommt nichts mehr nach, wird nach dem Abstand neu gesendet
        await self.neu("Brot")
        self.app[K_DB].ausfuehren("UPDATE aufgabe SET versucht=versucht-200 WHERE uebertragen=0")
        await liste.uebertragen()
        self.assertEqual(self.texte(), ["Post", "Arzt", "Brot"])

    async def test_verschwundene_liste_faellt_auf(self):
        await self.neu("A")
        self.assertEqual((await self.heute())["aufgabenliste"]["stand"], "da")
        self.ha.weg = True
        d = await self.heute()
        self.assertEqual(d["aufgabenliste"]["stand"], "gestoert")
        self.assertTrue(any("todo.aufgaben gibt es in Home Assistant nicht" in f for f in d["fehler"]))

    async def test_gleicher_text_anderer_tag(self):
        giessen = [{"text": "Blumen gießen", "faellig": "2030-01-04"}, {"text": "Blumen gießen", "faellig": "2030-01-07"}, {"text": "blumen gießen", "faellig": "2030-01-07"}]
        self.assertEqual((await self.notiz(giessen, aufnahme="Notiz.txt"))[1]["neu"], 2)
        self.app[K_DB].ausfuehren("UPDATE aufgabe SET angelegt=angelegt-90000")
        self.assertEqual((await self.notiz(giessen[:1], aufnahme="Notiz.txt"))[1]["neu"], 1)      # Wochen später derselbe Dateiname: neue Aufgabe

    async def test_eingesprochen(self):
        k, zwei = M(), [{"text": "Reifen wechseln", "faellig": "2030-03-01"}, {"text": "Öl  kaufen\n", "faellig": "bald"}]
        self.assertEqual((await self.notiz(zwei, k, ausweis="falsch"))[0], 401)
        self.assertEqual((await self.notiz(zwei, k, ausweis=GUT))[0], 401)
        self.assertEqual(await self.notiz(zwei, k), (200, {"ok": True, "neu": 2, "wartet": 0, "grund": ""}))
        self.assertEqual((await self.notiz([{"text": "Räder umstecken"}], k))[1]["neu"], 0)          # dieselbe Aufnahme, anders formuliert
        self.assertEqual((await self.notiz([{"text": "reifen wechseln", "faellig": "2030-03-01"}, {"text": "Brot"}]))[1]["neu"], 1)    # Aufnahme ersetzt: nur das Neue
        self.assertEqual(self.texte(), ["Reifen wechseln", "Öl kaufen", "Brot"])
        self.assertEqual((self.ha.punkte[0]["due"], "due" in self.ha.punkte[1]), ("2030-03-01", False))
        self.assertIn("Fällig laut Notiz: bald · Eingesprochen am", self.ha.punkte[1]["description"])
        lang = "x" * 900
        await self.notiz([{"text": lang}], aufnahme="b")
        self.assertEqual((len(self.ha.punkte[-1]["summary"]), lang in self.ha.punkte[-1]["description"]), (200, True))
        for schlecht in ([], [{"text": " "}], [{}], ["x"], "x", [{"text": "a"}] * 101):
            self.assertEqual((await self.notiz(schlecht))[0], 400, schlecht)
        self.assertEqual((await self.notiz(zwei, "kurz"))[0], 400)
        self.assertEqual((await self.c.get("/api/aufgaben", allow_redirects=False)).status in (401, 404, 405), True)

    async def test_ausfall_ist_sichtbar_und_wird_nachgeholt(self):
        self.ha.punkte.append({"uid": "x", "summary": "alt", "status": "needs_action"})
        self.ha.stoerung = True
        self.assertEqual((await self.notiz([{"text": "Arzt anrufen"}]))[1], {"ok": True, "neu": 1, "wartet": 1, "grund": "Home Assistant meldet Fehler 503."})
        self.assertEqual((await self.neu("Selbst getippt"))[1], {"ok": True, "wartet": 2})
        d = await self.heute()
        self.assertTrue(any("Aufgabenliste nicht lesbar" in f for f in d["fehler"]))
        self.assertIn("[[2 Aufgaben sind noch nicht in Home Assistant]]", d["guide"]["wichtig"][0]["text"])
        self.assertEqual([(a["titel"], a["zusatz"], a["id"]) for a in d["guide"]["agenda"]],
                         [(t, "ohne Datum · noch nicht in Home Assistant", "") for t in ("Arzt anrufen", "Selbst getippt")])
        self.ha.stoerung = False
        await self.app[K_AUFGABEN].uebertragen()
        self.assertEqual(self.texte(), ["alt", "Arzt anrufen", "Selbst getippt"])
        self.assertEqual((await self.heute())["guide"]["wichtig"], [])

    async def test_fehlende_liste_kein_recht_und_abgelehntes(self):
        self.ha.weg = True
        self.assertIn("gibt es in Home Assistant nicht", (await self.notiz([{"text": "A"}]))[1]["grund"])
        d = await self.heute()
        self.assertEqual((d["aufgabenliste"]["stand"], [f for f in d["fehler"] if "Aufgabenliste" in f]), ("fehlt", []))
        self.ha.weg, self.ha.gesperrt = False, True
        await self.app[K_AUFGABEN].uebertragen()
        self.assertIn("Konto ohne Schreibrecht", self.app[K_AUFGABEN].wartend()[0]["fehler"])
        self.assertIn("lässt es nicht zu", (await self.entscheid("ha:x", True))["fehler"])
        self.ha.gesperrt = False
        await self.notiz([{"text": "abgelehnt"}, {"text": "B"}], aufnahme="c")      # eine abgelehnte hält die anderen nicht auf
        self.assertEqual((self.texte(), [z["text"] for z in self.app[K_AUFGABEN].wartend()]), (["A", "B"], ["abgelehnt"]))

    async def test_getippt_nur_mit_marke_und_gueltigen_angaben(self):
        self.assertEqual((await self.c.post("/api/tag/aufgabe", json={"text": "x", "marke": M()})).status, 403)
        for text, faellig, marke in (("", "", M()), ("x" * 501, "", M()), ("x", "2026-13-01", M()), ("x", "", "kurz")):
            self.assertEqual((await self.neu(text, faellig, marke))[0], 400)
        self.c.session.cookie_jar.clear()
        self.assertEqual((await self.neu("x"))[0], 401)
        self.assertEqual(self.ha.punkte, [])

    async def test_ohne_home_assistant(self):
        self.app[K_DB].ausfuehren("UPDATE dienst SET zustand='gefunden' WHERE art='homeassistant'")
        self.assertEqual((await self.neu("x"))[0], 409)
        self.assertEqual((await self.notiz([{"text": "x"}]))[0], 409)           # der Assistent behält sie dann selbst
        self.assertEqual((await self.heute())["aufgabenliste"]["stand"], "fehlt")

    def test_aufgaben_des_assistenten_gehen_nie_verloren(self):
        """Was der Assistent noch nicht übergeben hat, bleibt sichtbar; was in der Liste steht, erscheint nur einmal."""
        e = lambda nr, **d: {"id": nr, "typ": "aufgabe", "tag": "2026-01-01", "text": f"t{nr}", "daten": {"faellig": "", **d}}
        g = guide.erstellen({"eintraege": [e(1, uebergabe="offen", kennung="a"), e(2, uebergabe="offen", kennung="b"), e(3, uebergabe="fertig"), e(4, uebergabe="privat"),
                                           e(5), e(6, uebergabe="offen", erledigt="2026-01-02")],
                             "aufgabenliste": {"stand": "da", "punkte": [{"id": "ha:u", "text": "aus HA", "faellig": "2026-03-02", "uhrzeit": "10:30"}], "wartend": [], "angenommen": ["a"]}},
                            dt.datetime(2026, 3, 1, 9, 0))
        self.assertEqual([(a["titel"], a["wann"], a["id"]) for a in g["agenda"]], [("aus HA", "10:30", "ha:u"), ("t2", "", "2"), ("t4", "", "4")])


if __name__ == "__main__":
    unittest.main()
