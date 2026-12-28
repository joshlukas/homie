"""Einkaufsliste in Home Assistant: eintragen, abhaken, zurückholen, ändern, Wiederholungen, Ausfälle, Foto vom Zettel."""
import secrets
import tempfile
import time
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from homie import einkauf, meintag, module
from homie.config import laden
from homie.server import K_ABLAGE, K_DB, K_EINKAUF, app_bauen

GUT, NOTIZ, PW = secrets.token_urlsafe(16), secrets.token_urlsafe(16), secrets.token_urlsafe(18)
N = lambda: secrets.token_hex(8)
neu = lambda *texte: [{"nr": N(), "id": "", "art": "neu", "text": t} for t in texte]
aendern = lambda text, neu_, uid="": {"nr": N(), "art": "aendern", "id": uid, "text": text, "neu": neu_}
haken = lambda text, an=True, uid="": {"nr": N(), "art": "haken", "id": uid, "text": text, "erledigt": an}


class FalschesHA:
    """Wie die Integration „Einkaufsliste“ (2026.12): nur Text und Häkchen, unbekannte Nummer → 500, Beschreibung → 400."""

    def __init__(self):
        self.punkte, self.befehle, self.weg, self.stoerung, self.taub, self.verschluckt = [], [], False, False, False, 0

    def dazu(self, text, fertig=False):
        self.punkte.append({"uid": secrets.token_hex(16), "summary": text, "status": "completed" if fertig else "needs_action"})

    async def dienst(self, r):
        was, d = r.match_info["was"], await r.json()
        if self.stoerung:
            return web.Response(status=503)
        if r.headers.get("Authorization") != f"Bearer {GUT}":
            return web.Response(status=401)
        if was == "get_items":
            if self.weg:
                return web.json_response({}, status=500)
            return web.json_response({"service_response": {d["entity_id"]: {"items": self.punkte}}})
        self.befehle.append((was, {k: v for k, v in d.items() if k != "entity_id"}))
        if set(d) - {"entity_id", "item", "status", "rename"} or d["item"] == "abgelehnt":
            return web.json_response({"message": "ungültig"}, status=400)
        if self.taub:
            return web.json_response([])
        if was == "add_item":
            self.dazu(d["item"])
        else:
            p = next((p for p in self.punkte if p["uid"] == d["item"]), None)
            if p is None:
                return web.Response(status=500)
            p.update({"status": d.get("status", p["status"]), "summary": d.get("rename", p["summary"])})
        if self.verschluckt:                    # ausgeführt, aber die Antwort kommt nicht an
            self.verschluckt -= 1
            return web.Response(status=502)
        return web.json_response([])


class Einkaufsliste(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        meintag._merker.clear()
        self.ha, a = FalschesHA(), web.Application()
        leer = lambda r: web.json_response([])
        a.add_routes([web.post("/api/services/todo/{was}", self.ha.dienst), web.get("/api/states/{e}", lambda r: web.Response(status=404 if self.ha.weg else 503)), web.get("/api/states", leer), web.get("/api/calendars", leer)])
        self.zettel, self.bilder = (200, {"ok": True, "eintraege": [" Brot ", "", 7, "Saft\n1 l"]}), []

        async def foto(r):
            self.bilder.append((r.headers.get("Authorization"), r.content_type, await r.read()))
            return web.json_response(self.zettel[1], status=self.zettel[0])
        n = web.Application()
        n.add_routes([web.post("/api/einkauf/foto", foto)])
        self.has, self.nds = TestServer(a, host="127.0.0.1"), TestServer(n, host="127.0.0.1")
        await self.has.start_server()
        await self.nds.start_server()
        self.tmp = tempfile.TemporaryDirectory()
        await self.starten()

    async def starten(self, **umgebung):
        self.app = app_bauen(laden({"HOMIE_DATA": self.tmp.name, "HOMIE_DOCKER_LESEN": "0", **umgebung}), erkundung_ziele=[])
        self.c = TestClient(TestServer(self.app))
        await self.c.start_server()
        await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW}, allow_redirects=False)
        await self.c.post("/login", data={"passwort": PW}, allow_redirects=False)
        self.csrf = (await (await self.c.get("/onboarding")).text()).split('name="csrf" value="')[1].split('"')[0]
        for art, server, token in (("homeassistant", self.has, GUT), ("assistent", self.nds, NOTIZ)):
            nr = self.app[K_DB].ausfuehren("INSERT INTO dienst (art,name,adresse,zustand,gefunden,details) VALUES (?,?,?,'verbunden',?,'{}')", (art, art, f"http://127.0.0.1:{server.port}", int(time.time()))).lastrowid
            self.app[K_ABLAGE].setzen(module.schluesselname(nr, "token"), token)

    async def asyncTearDown(self):
        await self.c.close()
        await self.has.close()
        await self.nds.close()
        self.tmp.cleanup()

    async def tun(self, *schritte):
        r = await self.c.post("/api/einkauf", json={"schritte": list(schritte)}, headers={"X-Homie-CSRF": self.csrf})
        return r.status, await r.json()

    def liste(self):
        return [(p["summary"], p["status"] == "completed") for p in self.ha.punkte]

    async def test_eintragen_abhaken_zurueckholen_aendern(self):
        st, d = await self.tun(*neu("Milch", "Wasser 1,5 l", " milch. "))
        self.assertEqual((st, d["ok"], d["schon"], self.liste()), (200, True, ["milch."], [("Milch", False), ("Wasser 1,5 l", False)]))
        uid = d["punkte"][0]["id"]
        await self.tun(haken("Milch", uid=uid))
        self.assertEqual(self.liste()[0], ("Milch", True))
        await self.tun(haken("Milch", False, uid))
        await self.tun(aendern("Milch", "2 Milch", uid))
        self.assertEqual(self.liste(), [("2 Milch", False), ("Wasser 1,5 l", False)])
        self.assertEqual({b[0] for b in self.ha.befehle}, {"add_item", "update_item"})      # gelöscht wird nie

    async def test_schon_gekauftes_kommt_zurueck_statt_doppelt(self):
        self.ha.dazu("Butter", True)
        await self.tun(*neu("butter"))
        self.assertEqual(self.liste(), [("Butter", False)])

    async def test_ohne_netz_gesammelt(self):
        """Im Funkloch eingetragen, geändert und abgehakt: Das Handy kennt noch keine Nummer, alles kommt in einem Zug."""
        self.ha.dazu("Brot")
        st, d = await self.tun(*neu("Kase", "Reis"), aendern("Kase", "Käse", ""), haken("Käse"), haken("Brot", uid=self.ha.punkte[0]["uid"]))
        self.assertEqual((st, self.liste()), (200, [("Brot", True), ("Kase", False), ("Reis", False)][:1] + [("Käse", True), ("Reis", False)]))

    async def test_zweimal_dasselbe_aendert_nichts(self):
        reihe = [*neu("Eier", "Mehl"), haken("Eier")]
        self.ha.verschluckt = 1
        self.assertEqual((await self.tun(*reihe))[0], 502)
        for _ in range(3):
            self.assertEqual((await self.tun(*reihe))[0], 200)
        self.assertEqual(self.liste(), [("Eier", True), ("Mehl", False)])

    async def test_wiederholung_ueberschreibt_nichts(self):
        """Ausgeführt, aber die Antwort ging verloren: Was inzwischen geschah, bleibt."""
        reihe = [*neu("Kase"), aendern("Kase", "Käse")]
        for _ in range(3):
            await self.tun(*reihe)
        self.assertEqual(self.liste(), [("Käse", False)])
        for schritt, danach in ((neu("Brot")[0], haken("Brot")), (haken("Käse"), haken("Käse", False)), (aendern("Brot", "Toast"), aendern("Toast", "Vollkorntoast"))):
            self.ha.verschluckt = 1                            # Home Assistant tut es, Homie erfährt es nicht
            self.assertEqual((await self.tun(schritt))[0], 502)
            if schritt["art"] != "haken":                      # bei Häkchen gewinnt nach unklarem Ausgang der wiederholte Schritt
                await self.tun(danach)
            stand = self.liste()
            self.assertEqual((await self.tun(schritt))[0], 200)
            if schritt["art"] == "aendern":                    # inzwischen zweimal umbenannt: lieber noch einmal da als verloren
                stand.append(("Toast", False))
            self.assertEqual(self.liste(), stand, schritt)
        # Homie weiß, dass es ausgeführt ist, nur das Handy nicht: Dann zählt auch beim Häkchen, was danach kam
        self.ha.dazu("Eier")
        x = haken("Eier")
        await self.tun(x)
        await self.tun(haken("Eier", False))
        await self.tun(x)
        self.assertIn(("Eier", False), self.liste())

    async def test_umbenennen_auf_vorhandenes(self):
        self.ha.dazu("Milch")
        self.ha.dazu("Mlich")
        d = (await self.tun(aendern("Mlich", "milch", self.ha.punkte[1]["uid"])))[1]
        self.assertEqual((d["schon"], self.liste()), (["milch"], [("Milch", False), ("Mlich", True)]))
        await self.tun(aendern("Milch", "MILCH", self.ha.punkte[0]["uid"]))      # nur die Schreibweise geändert
        self.assertEqual(self.liste()[0], ("MILCH", False))

    async def test_spaeter_umbenannt_bleibt(self):
        self.ha.dazu("Brot")
        uid = self.ha.punkte[0]["uid"]
        x = aendern("Brot", "Toast", uid)
        self.ha.verschluckt = 1
        await self.tun(x)
        await self.tun(aendern("Toast", "Vollkorntoast", uid))
        self.assertEqual(((await self.tun(x))[0], self.liste()), (200, [("Vollkorntoast", False)]))

    async def test_erfolg_ohne_wirkung_und_dann_weg(self):
        """Die Liste verschwindet mitten im Zug: Home Assistant sagt „ok“, das Nachlesen scheitert. Beim nächsten Mal muss alles ankommen."""
        reihe, echt = neu("Milch", "Brot"), self.ha.punkte
        liste = self.app[K_EINKAUF]
        lesen, n = liste._lesen, [0]

        async def einmal(*a, **k):
            n[0] += 1
            if n[0] == 2:
                raise einkauf.AufgabenFehler("weg")
            return await lesen(*a, **k)
        liste._lesen, self.ha.taub = einmal, True
        self.assertEqual((await self.tun(*reihe))[0], 502)
        self.ha.taub = False
        self.assertEqual(((await self.tun(*reihe))[0], self.liste(), echt is self.ha.punkte), (200, [("Milch", False), ("Brot", False)], True))

    async def test_gleicher_text_offen_und_abgehakt(self):
        self.ha.dazu("Milch", True)
        self.ha.dazu("Milch")
        d = (await self.tun(haken("Milch", False, self.ha.punkte[0]["uid"])))[1]
        self.assertEqual((d["schon"], self.liste()), (["Milch"], [("Milch", True), ("Milch", False)]))

    async def test_halbes_emoji(self):
        r = await self.c.post("/api/einkauf", data=b'{"schritte":[{"nr":"12345678","art":"neu","text":"a\\ud83d"}]}', headers={"X-Homie-CSRF": self.csrf, "Content-Type": "application/json"})
        self.assertEqual((r.status, self.liste()), (200, [("a", False)]))

    async def test_inzwischen_geloescht(self):
        self.assertEqual((await self.tun(haken("Weg", True, "alt")))[0], 200)
        self.assertEqual(self.liste(), [])
        await self.tun(haken("Doch", False, "alt"), aendern("X", "Y", "alt2"))
        self.assertEqual(self.liste(), [("Doch", False), ("Y", False)])

    async def test_hinweis_auf_aehnliches(self):
        self.ha.dazu("Milch")
        self.ha.dazu("Tomaten", True)
        d = (await self.tun(*neu("2 l Milch", "Milchreis", "500 g Tomaten")))[1]
        self.assertEqual(d["aehnlich"], [{"text": "2 l Milch", "vorhanden": "Milch"}])
        for a, b in (("Cola 1,5 L", "cola"), ("3x Butter", "butter"), ("6er Eier", "eier"), ("Saft 6-Pack", "saft"), ("7up", "7up"), ("Vitamin B12", "vitamin b12"), ("12", ""), ("Öl 1 Flasche", "öl")):
            self.assertEqual(einkauf.ware(a), b, a)

    async def test_ausfall_und_taube_liste(self):
        self.ha.stoerung = True
        self.assertEqual((await self.tun(*neu("A")))[1], {"ok": False, "fehler": "Home Assistant meldet Fehler 503."})
        self.assertEqual((await (await self.c.get("/api/einkauf")).json())["stand"], "gestoert")
        self.assertIsNone((await (await self.c.get("/api/tag")).json())["einkauf_offen"])
        self.ha.stoerung, self.ha.taub = False, True          # Home Assistant sagt „ok“ und tut nichts
        self.ha.dazu("B")
        for schritt in (*neu("A"), haken("B"), aendern("B", "Be")):
            self.assertIn("nicht übernommen", (await self.tun(schritt))[1]["fehler"])
        self.ha.taub = False
        d = (await self.tun(*neu("abgelehnt", "C")))[1]       # Abgelehntes hält den Rest nicht auf
        self.assertEqual((d["abgelehnt"], self.liste()), (["abgelehnt"], [("B", False), ("C", False)]))
        self.ha.weg = True
        d = await (await self.c.get("/api/einkauf")).json()
        self.assertEqual((d["stand"], "todo.einkaufsliste gibt es" in d["grund"]), ("fehlt", True))

    async def test_heute_und_menue(self):
        self.assertEqual((await (await self.c.get("/api/tag")).json())["einkauf_offen"], 0)
        await self.tun(*neu("A", "B"), haken("A"))
        self.assertEqual((await (await self.c.get("/api/tag")).json())["einkauf_offen"], 1)
        seite = await (await self.c.get("/m/einkauf")).text()
        self.assertEqual((seite.count('href="/m/einkauf"'), 'id="foto"' in seite), (1, True))
        r = await self.c.get("/static/einkauf-sw.js")
        self.assertEqual(r.headers["Service-Worker-Allowed"], "/")
        await self.c.close()
        await self.starten(HOMIE_EINKAUF_LISTE="")
        self.assertEqual(((await self.c.get("/m/einkauf")).status, 'href="/m/einkauf"' in await (await self.c.get("/onboarding")).text()), (404, False))

    async def test_eingesprochen(self):
        async def notiz(einkauf_, ausweis=NOTIZ):
            r = await self.c.post("/api/aufgaben", json={"aufnahme": "a", "kennung": "0" * 32, "einkauf": einkauf_ if isinstance(einkauf_, str) else [{"nr": f"{i:032d}:{t}"[:60], "text": t} for i, t in enumerate(einkauf_)]}, headers={"Authorization": f"Bearer {ausweis}"})
            return r.status, await r.json()
        self.assertEqual((await notiz(["Milch"], GUT))[0], 401)
        for _ in range(2):
            self.assertEqual((await notiz(["Milch", "Brot"]))[0], 200)
        self.assertEqual(self.liste(), [("Milch", False), ("Brot", False)])
        for schlecht in ([], "Milch", [""], [None], ["x" * 201], ["a"] * 101):
            self.assertEqual((await notiz(schlecht))[0], 400, schlecht)
        self.assertIn("nicht angenommen: abgelehnt", (await notiz(["Milch", "abgelehnt"]))[1]["fehler"])
        self.ha.stoerung = True
        self.assertEqual((await notiz(["Salz"]))[0], 502)          # nicht „ok“: Der Assistent behält es und versucht es wieder

    async def test_foto(self):
        async def foto(inhalt=b"bild", art="image/jpeg", marke=True):
            r = await self.c.post("/api/einkauf/foto", data=inhalt, headers={"Content-Type": art, **({"X-Homie-CSRF": self.csrf} if marke else {})})
            return r.status, (await r.json()) if marke else None
        self.assertEqual(await foto(), (200, {"ok": True, "eintraege": ["Brot", "Saft 1 l"]}))
        self.assertEqual((self.bilder, self.liste()), ([(f"Bearer {NOTIZ}", "image/jpeg", b"bild")], []))      # nur gelesen, nichts eingetragen
        self.assertEqual([(await foto(art="image/svg+xml"))[0], (await foto(b""))[0], (await foto(marke=False))[0]], [415, 413, 403])
        self.zettel = (404, {"fehler": "unbekannt"})
        self.assertIn("noch keine Einkaufszettel", (await foto())[1]["fehler"])
        self.zettel = (502, {"ok": False, "fehler": "Nicht lesbar."})
        self.assertEqual(await foto(), (502, {"ok": False, "fehler": "Nicht lesbar."}))

    async def test_nur_angemeldet_und_nur_gueltiges(self):
        self.assertEqual((await self.c.post("/api/einkauf", json={"schritte": neu("x")})).status, 403)
        for schlecht in ([], neu(""), neu("x" * 201), [{"art": "loeschen", "text": "x"}], [{"art": "haken", "text": "x"}], [{"art": "aendern", "text": "x", "neu": " "}], ["x"], neu(*"ab") * 51, [{"art": "neu", "text": 5}]):
            self.assertEqual((await self.tun(*schlecht))[0], 400, schlecht)
        self.c.session.cookie_jar.clear()
        self.assertEqual([(await self.c.get("/api/einkauf")).status, (await self.tun(*neu("x")))[0]], [401, 401])
        self.assertEqual(self.ha.befehle, [])


if __name__ == "__main__":
    unittest.main()
