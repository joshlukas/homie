"""Prüft den Eingang: Originale kommen bytegleich an, nichts geht bei Abbruch oder Absturz verloren, nichts liegt doppelt."""
import asyncio
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from homie import eingang, module
from homie.config import laden
from homie.db import Datenbank
from homie.server import K_ABLAGE, K_AUFTRAEGE, K_DB, K_EINGANG, app_bauen

PW = secrets.token_urlsafe(18)
neu = lambda: str(uuid.uuid4())
sha = lambda b: hashlib.sha256(b).hexdigest()


class Strom:
    """Ersatz für den Datenstrom einer Anfrage."""
    def __init__(self, *teile, haengt=False):
        self.teile, self.haengt = list(teile), haengt

    async def readany(self):
        if self.teile:
            return self.teile.pop(0)
        if self.haengt:
            await asyncio.sleep(30)
        return b""


class MitHomie(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = app_bauen(laden({"HOMIE_DATA": self.tmp.name, "HOMIE_DOCKER_LESEN": "0", "HOMIE_EINGANG_MAX_MB": "2", "HOMIE_EINGANG_FREI_GB": "0"}))
        self.ein = self.app[K_EINGANG]
        self.c = TestClient(TestServer(self.app))
        await self.c.start_server()
        await self.c.post("/einrichten", data={"passwort": PW, "wiederholung": PW})
        self.csrf = re.search(r'name="csrf" value="([^"]+)"', await (await self.c.get("/onboarding")).text())[1]

    async def asyncTearDown(self):
        await self.c.close()
        self.tmp.cleanup()

    async def senden(self, inhalt, kennung=None, art="datei", name="", **kopf):
        k = {"X-Homie-CSRF": self.csrf, "X-Eingang-Id": kennung or neu(), "X-Eingang-Art": art, "X-Eingang-Name": quote(name),
             "Content-Type": "application/octet-stream", **{f"X-Eingang-{n}": w for n, w in kopf.items()}}
        r = await self.c.post("/api/eingang", data=inhalt, headers=k)
        return r.status, await r.json()

    async def tun(self, kennung, was):
        return (await self.c.post(f"/api/eingang/{kennung}/{was}", headers={"X-Homie-CSRF": self.csrf})).status

    async def liste(self, zusatz=""):
        return (await (await self.c.get("/api/eingang" + zusatz)).json())["eintraege"]

    def reste(self):
        return list((Path(self.tmp.name) / "eingang" / "tmp").iterdir())


class Schnittstelle(MitHomie):
    async def test_nur_angemeldet_und_mit_sicherheitsmarke(self):
        kopf = {"X-Eingang-Id": neu(), "X-Eingang-Art": "datei", "Content-Type": "application/octet-stream"}
        self.assertEqual((await self.c.post("/api/eingang", data=b"x", headers=kopf)).status, 403)
        self.assertEqual((await self.c.post(f"/api/eingang/{neu()}/endgueltig")).status, 403)
        self.c.session.cookie_jar.clear()
        self.assertEqual((await self.c.post("/api/eingang", data=b"x", headers={**kopf, "X-Homie-CSRF": self.csrf})).status, 401)
        self.assertEqual((await self.c.get("/api/eingang")).status, 401)
        self.assertEqual((await self.c.get(f"/eingang/{neu()}/original", allow_redirects=False)).status, 303)
        self.assertEqual(self.app[K_DB].alle("SELECT * FROM eingang"), [])

    async def test_bytes_bleiben_gleich_und_alles_steht_in_der_liste(self):
        gross = secrets.token_bytes(1_500_000)
        proben = [("datei", gross, "Entwurf äöü.zip"), ("text", "Zeile eins\r\nZeile zwei\n".encode(), ""), ("link", b"https://beispiel.example/a?b=1", ""),
                  ("link", b"kein Link, sondern Text", ""), ("datei", b"\x00\xff" * 10, "")]
        for art, inhalt, name in proben:
            k = neu()
            self.assertEqual(await self.senden(inhalt, k, art, name, Sha256=sha(inhalt), Groesse=str(len(inhalt)), Quelle="auswahl"), (200, {"ok": True, "id": k}))
            r = await self.c.get(f"/eingang/{k}/original")
            self.assertEqual(await r.read(), inhalt)
        L = await self.liste()
        self.assertEqual([(e["art"], e["titel"]) for e in L], [("datei", "Datei ohne Namen"), ("text", "kein Link, sondern Text"), ("link", "https://beispiel.example/a?b=1"),
                                                               ("text", "Zeile eins"), ("datei", "Entwurf äöü.zip")])
        self.assertEqual({e["zustand"] for e in L}, {"gespeichert"})
        self.assertEqual(self.reste(), [])

    async def test_erneutes_senden_legt_nichts_doppelt_an(self):
        k = neu()
        for _ in range(2):
            self.assertEqual(await self.senden(b"eins", k), (200, {"ok": True, "id": k}))
        self.assertEqual((await self.senden(b"zwei", k))[0], 409)
        self.assertEqual(await (await self.c.get(f"/eingang/{k}/original")).read(), b"eins")
        # gleichzeitig: gleicher Inhalt gelingt allen, von zwei verschiedenen Inhalten gewinnt genau einer
        k = neu()
        self.assertEqual([s for s, _ in await asyncio.gather(*[self.senden(b"gleich", k) for _ in range(3)])], [200] * 3)
        k = neu()
        self.assertEqual(sorted(s for s, _ in await asyncio.gather(self.senden(b"a", k), self.senden(b"b", k))), [200, 409])
        self.assertEqual(len(await self.liste()), 3)
        # gleicher Inhalt unter neuer Kennung wird aufgehoben, aber gekennzeichnet
        await self.senden(b"eins")
        L = await self.liste()
        self.assertEqual((L[0]["schon_am"], L[-1]["schon_am"]), (L[-1]["angelegt"], None))

    async def test_grenzen_und_falsche_angaben(self):
        self.assertEqual((await self.senden(b"x" * (2 * 1024 ** 2 + 1)))[0], 413)
        self.assertEqual((await self.senden(b"x", Groesse="3000000"))[0], 413)
        self.assertEqual((await self.senden(b"x", Groesse="2"))[0], 422)
        self.assertEqual((await self.senden(b"x", Sha256=sha(b"y")))[0], 422)
        self.assertEqual((await self.senden(b""))[0], 400)
        for falsch in ({"kennung": "../../homie.sqlite"}, {"kennung": str(uuid.uuid1())}, {"art": "ordner"}, {"Groesse": "viel"}, {"Sha256": "abc"}):
            self.assertEqual((await self.senden(b"x", **falsch))[0], 400, falsch)
        knapp = mock.Mock(free=2 * 1024 ** 3)
        self.ein.frei, self.ein.frei_klein = 5 * 1024 ** 3, 1024 ** 3
        with mock.patch("homie.eingang.shutil.disk_usage", return_value=knapp):
            self.assertEqual((await self.senden(b"x"))[0], 507)
            self.assertEqual((await self.senden(b"Notiz", art="text"))[0], 200)       # kleine Texte dürfen noch
        self.assertEqual((len(await self.liste()), self.reste()), (1, []))

    async def test_papierkorb_und_endgueltig(self):
        k = neu()
        await self.senden(b"weg damit", k, name="alt.txt")
        self.assertEqual(await self.tun(k, "endgueltig"), 404)                          # nur aus dem Papierkorb
        self.assertEqual(await self.tun(k, "loeschen"), 200)
        self.assertEqual((await self.liste(), len(await self.liste("?papierkorb=1"))), ([], 1))
        self.assertEqual(await self.tun(k, "wiederherstellen"), 200)
        self.assertEqual(len(await self.liste()), 1)
        await self.tun(k, "loeschen")
        self.assertEqual(await self.tun(k, "endgueltig"), 200)
        self.assertEqual((await self.c.get(f"/eingang/{k}/original")).status, 404)
        z = dict(self.app[K_DB].eine("SELECT * FROM eingang"))
        self.assertEqual((z["zustand"], z["titel"], z["dateiname"], z["sha256"]), ("endgueltig", "", "", sha(b"weg damit")))
        self.assertEqual(await self.senden(b"weg damit", k), (200, {"ok": True, "id": k, "geloescht": True}))
        self.assertEqual((await self.liste(), await self.liste("?papierkorb=1")), ([], []))
        self.assertEqual([p for p in Path(self.tmp.name, "eingang").rglob("*") if p.is_file()], [])

    async def test_boesartige_namen_und_html_nur_als_download(self):
        k = neu()
        await self.senden(b"<script>alert(1)</script>", k, name="../../etc/Rechnung\u202efdp.html\r\nSet-Cookie: a=b", Mime="text/html")
        r = await self.c.get(f"/eingang/{k}/original")
        self.assertEqual((r.headers["Content-Type"], r.headers["X-Content-Type-Options"]), ("application/octet-stream", "nosniff"))
        self.assertTrue(r.headers["Content-Disposition"].startswith("attachment;"))
        self.assertIn("sandbox", r.headers["Content-Security-Policy"])
        self.assertNotIn("Set-Cookie", r.headers)
        titel = (await self.liste())[0]["titel"]
        self.assertEqual(titel, "Rechnungfdp.htmlSet-Cookie: a=b")
        self.assertEqual(eingang.sauberer_name("a" * 300 + ".pdf")[-5:], "a.pdf")
        self.assertEqual(eingang.sauberer_name(" .. "), "")

    async def test_titel_eines_links_behaelt_seinen_schraegstrich(self):
        await self.senden(b"https://beispiel.example/1", art="link", name="Band A/B \u2013 Heft 11/2030\nneu")
        self.assertEqual((await self.liste())[0]["titel"], "Band A/B \u2013 Heft 11/2030 neu")

    async def test_liste_in_abschnitten(self):
        for n in range(4):
            await self.senden(b"%d" % n)
        a = await asyncio.to_thread(self.ein.liste, False, 0, 3)
        b = await asyncio.to_thread(self.ein.liste, False, a["eintraege"][-1]["nr"], 3)
        self.assertEqual((len(a["eintraege"]), a["weitere"], len(b["eintraege"]), b["weitere"]), (3, True, 1, False))


JPEG = b"\xff\xd8\xff\xe0" + b"bild" * 900


class Weitergabe(MitHomie):
    """Kopien an den Notiz-Assistenten: erst nach dem Speichern, nie von selbst ein zweites Mal."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.bekommen, self.antwort = [], lambda: web.json_response({"ok": True, "name": "x"})

        async def aufnahme(request):
            self.bekommen.append((request.headers["Content-Type"], request.headers["X-Aufnahme-Zeit"], await request.read()))
            return self.antwort()
        dienst = web.Application()
        dienst.add_routes([web.post("/api/aufnahme", aufnahme)])
        self.dienst = TestServer(dienst)
        await self.dienst.start_server()
        db = self.app[K_DB]
        nr = db.ausfuehren("INSERT INTO dienst (art, name, adresse, zustand, gefunden, details) VALUES ('assistent','Assistent',?,'verbunden',0,?)",
                           (f"http://127.0.0.1:{self.dienst.port}", json.dumps({"kennung": "notizdienst"}))).lastrowid
        self.app[K_ABLAGE].setzen(module.schluesselname(nr, "token"), "nur-fuer-den-test")

    async def asyncTearDown(self):
        await super().asyncTearDown()
        await self.dienst.close()

    async def stand(self, k):
        while self.app[K_AUFTRAEGE]:
            await asyncio.sleep(0.01)
        return next((e["weiter_stand"], e["weiter_text"]) for e in await self.liste() if e["id"] == k)

    async def weiter(self, k, ziel, zusatz=""):
        return await self.tun(k, f"weiter/{ziel}{zusatz}")

    async def test_nur_ablegen_gibt_nichts_weiter(self):
        k = neu()
        await self.senden(JPEG, k)
        self.assertEqual((await self.stand(k), self.bekommen), (("", ""), []))
        # nachträglich, auf Wunsch
        self.assertEqual(await self.weiter(k, "beleg"), 200)
        self.assertEqual((await self.stand(k))[0], "fertig")
        self.assertEqual([(a, i) for a, _, i in self.bekommen], [("image/jpeg", JPEG)])

    async def test_notiz_und_beleg_genau_einmal(self):
        n, b, b2 = neu(), neu(), neu()
        for _ in range(3):                                                                # Antwort ging verloren, das Gerät sendet erneut
            await self.senden("  Brot gekauft\n".encode(), n, "text", Ziel="notiz")
        for k in (b, b2):
            await self.senden(JPEG + k.encode(), k, Ziel="beleg", Zeit="1700000000")
        self.assertEqual([(await self.stand(k))[0] for k in (n, b, b2)], ["fertig"] * 3)
        self.assertEqual(len(self.bekommen), 3)
        self.assertIn(("text/plain; charset=utf-8", b"Brot gekauft"), [(a, i) for a, _, i in self.bekommen])
        # der Assistent benennt nach der Sekunde: zwei Belege vom selben Zeitpunkt dürfen sich dort nicht überschreiben
        self.assertEqual({z for a, z, _ in self.bekommen if a == "image/jpeg"}, {"1700000000", "1700000001"})
        self.assertEqual(await self.weiter(n, "notiz"), 409)
        self.assertEqual(await self.weiter(n, "notiz", "?trotzdem=1"), 409)
        self.assertEqual(await (await self.c.get(f"/eingang/{n}/original")).read(), b"  Brot gekauft\n")

    async def test_abgelehnt_ist_wiederholbar_unklar_nur_mit_bestaetigung(self):
        k = neu()
        self.antwort = lambda: web.json_response({"fehler": "Kein Platz"}, status=413)
        self.assertEqual((await self.senden(JPEG, k, Ziel="beleg"))[0], 200)              # gespeichert ist es trotzdem
        self.assertEqual((await self.stand(k))[0], "gescheitert")
        for unklar in (lambda: web.json_response({"fehler": "Speicher hängt"}, status=502), lambda: web.Response(text="kein JSON")):
            self.antwort = unklar
            self.assertEqual(await self.weiter(k, "beleg", "?trotzdem=1"), 200)
            self.assertEqual((await self.stand(k))[0], "unklar")
            self.assertEqual(await self.weiter(k, "beleg"), 409)
        self.assertEqual(len(self.bekommen), 3)
        self.antwort = lambda: web.json_response({"ok": True, "name": "x"})
        self.assertEqual(await self.weiter(k, "beleg", "?trotzdem=1"), 200)
        self.assertEqual((await self.stand(k))[0], "fertig")
        # gar nicht erreichbar: sicher nicht angekommen
        await self.dienst.close()
        k = neu()
        await self.senden(JPEG, k, Ziel="beleg")
        self.assertEqual((await self.stand(k))[0], "gescheitert")

    async def test_unklar_bleibt_unklar_bis_es_sicher_ankommt(self):
        k = neu()
        self.antwort = lambda: web.json_response({"fehler": "hängt"}, status=502)
        await self.senden(JPEG, k, Ziel="beleg")
        self.assertEqual((await self.stand(k))[0], "unklar")
        self.antwort = lambda: web.json_response({"fehler": "Kein Platz"}, status=413)        # sicher abgelehnt, klärt aber die erste Übergabe nicht
        await self.weiter(k, "beleg", "?trotzdem=1")
        self.assertEqual((await self.stand(k))[0], "unklar")
        self.assertEqual(await self.weiter(k, "beleg"), 409)
        self.antwort = lambda: web.json_response({"ok": True, "name": "x"})
        await self.weiter(k, "beleg", "?trotzdem=1")
        self.assertEqual((await self.stand(k))[0], "fertig")

    async def test_sekunde_bleibt_auch_nach_dem_loeschen_vergeben(self):
        a, b = neu(), neu()
        await self.senden(JPEG + b"a", a, Ziel="beleg", Zeit="1700000000")
        await self.stand(a)
        await self.tun(a, "loeschen")
        await self.tun(a, "endgueltig")
        await self.senden(JPEG + b"b", b, Ziel="beleg", Zeit="1700000000")
        await self.stand(b)
        self.assertEqual([z for _, z, _ in self.bekommen], ["1700000000", "1700000001"])

    async def test_ungeeignetes_wird_gespeichert_aber_nicht_uebergeben(self):
        for inhalt, art, ziel in ((b"%PDF-1.7", "datei", "beleg"), (JPEG, "datei", "notiz"), (b"x" * 20_001, "text", "notiz")):
            k = neu()
            self.assertEqual((await self.senden(inhalt, k, art, Ziel=ziel))[0], 200)
            self.assertEqual((await self.stand(k))[0], "gescheitert")
        self.assertEqual((await self.senden(b"x", Ziel="bank"))[0], 400)
        self.assertEqual(self.bekommen, [])

    async def test_neustart_wartendes_ja_begonnenes_nie_von_selbst(self):
        w, l = neu(), neu()
        for k in (w, l):
            await self.senden(JPEG + k.encode(), k)
        db = self.app[K_DB]
        db.ausfuehren("UPDATE eingang SET weiter='beleg', weiter_stand='wartet' WHERE id=?", (w,))
        db.ausfuehren("UPDATE eingang SET weiter='beleg', weiter_stand='laeuft' WHERE id=?", (l,))
        self.ein.aufraeumen()
        self.assertEqual((self.ein.weiter_wartend(), (await self.stand(l))[0]), ([w], "unklar"))
        self.assertEqual(len([z for z in await asyncio.gather(*[asyncio.to_thread(self.ein.weiter_nehmen, w) for _ in range(5)]) if z]), 1)

    async def test_seite_zeigt_auswahl_nur_mit_assistent(self):
        text = await (await self.c.get("/eingang")).text()
        for e in ('value="notiz"', 'value="beleg"', 'value="auszug"', 'data-weiter="1"'):
            self.assertIn(e, text)
        self.assertLess(text.index("/static/eingang-lager.js"), text.index("/static/eingang.js"))
        self.assertLess(text.index("/static/eingang.js"), text.index("/static/eingang-seite.js"))      # die Seite braucht die Warteschlange
        self.app[K_DB].ausfuehren("DELETE FROM dienst")
        text = await (await self.c.get("/eingang")).text()
        self.assertNotIn('value="notiz"', text)
        self.assertIn(">Ablegen</button>", text)


class Teilen(MitHomie):
    async def test_manifest_und_worker_oeffentlich_und_ohne_privates(self):
        self.c.session.cookie_jar.clear()
        r = await self.c.get("/static/homie.webmanifest")
        m = json.loads(await r.text())
        self.assertEqual((r.status, r.headers["Content-Type"], m["name"], m["share_target"]["action"]), (200, "application/manifest+json", "Homie", "/eingang/teilen"))
        for bild in m["icons"]:
            self.assertEqual((await self.c.get(bild["src"])).status, 200)
        r = await self.c.get("/static/sw.js")
        self.assertEqual((r.status, r.headers["Service-Worker-Allowed"], r.headers["Cache-Control"]), (200, "/eingang", "no-cache"))
        self.assertNotIn("Service-Worker-Allowed", (await self.c.get("/static/eingang.js")).headers)

    async def test_marke_des_geteilten_uebersteht_die_anmeldung(self):
        k = neu()
        self.c.session.cookie_jar.clear()
        for frage, ziel in ((f"?geteilt={k}", f"/login?geteilt={k}"), ("?geteilt=//boese.example", "/login"), ("", "/login")):
            self.assertEqual((await self.c.get("/eingang" + frage, allow_redirects=False)).headers["Location"], ziel)

    async def test_direktes_teilen_wird_immer_abgelehnt(self):
        for angemeldet in (True, False):
            r = await self.c.post("/eingang/teilen", data={"text": "x" * 200_000}, allow_redirects=False)
            self.assertEqual(r.status, 503)
            self.assertIn("Nicht gespeichert", await r.text())
            self.c.session.cookie_jar.clear()
        self.assertEqual(self.app[K_DB].alle("SELECT * FROM eingang"), [])


class Speicher(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daten = Path(self.tmp.name)
        self.db = Datenbank(self.daten / "homie.sqlite")
        self.ein = eingang.Eingang(self.db, self.daten, 1024 ** 2, 0, 0)

    def tearDown(self):
        self.db.schliessen()
        self.tmp.cleanup()

    def datei(self, k):
        return self.daten / "eingang" / self.db.eine("SELECT pfad FROM eingang WHERE id=?", (k,))["pfad"]

    async def test_stillstand_abbruch_und_zu_viele_zugleich(self):
        with mock.patch("homie.eingang.STILLSTAND", 0.05):
            with self.assertRaises(eingang.EingangFehler) as e:
                await self.ein.annehmen(Strom(b"halb", haengt=True), neu(), "datei")
            self.assertEqual(e.exception.status, 408)
        laufend = [asyncio.create_task(self.ein.annehmen(Strom(b"x", haengt=True), neu(), "datei")) for _ in range(3)]
        await asyncio.sleep(0.2)
        with self.assertRaises(eingang.EingangFehler) as e:
            await self.ein.annehmen(Strom(b"x"), neu(), "datei")
        self.assertEqual(e.exception.status, 503)
        for t in laufend:
            t.cancel()
        await asyncio.gather(*laufend, return_exceptions=True)
        self.assertEqual((list((self.daten / "eingang" / "tmp").iterdir()), self.db.alle("SELECT * FROM eingang")), ([], []))
        self.assertTrue((await self.ein.annehmen(Strom(b"x"), neu(), "datei"))["ok"])

    async def test_beschaedigte_und_fehlende_dateien_fallen_auf(self):
        k, k2 = neu(), neu()
        await self.ein.annehmen(Strom(b"heil"), k, "datei")
        await self.ein.annehmen(Strom(b"da"), k2, "datei")
        self.datei(k).write_bytes(b"hell")
        self.datei(k2).unlink()
        self.assertEqual(self.ein.nachpruefen(), 0)                                      # gerade erst geprüft
        self.assertEqual(self.ein.nachpruefen(aelter=-10), 2)
        fehler = {e["id"]: e["fehler"] for e in self.ein.liste()["eintraege"]}
        self.assertEqual(fehler, {k: eingang.VERAENDERT, k2: eingang.FEHLT})
        self.assertEqual(self.datei(k).read_bytes(), b"hell")                            # gemeldet, nicht angefasst
        for kennung, inhalt in ((k, b"heil"), (k2, b"da")):                              # noch einmal gesendet: wieder in Ordnung
            self.assertTrue((await self.ein.annehmen(Strom(inhalt), kennung, "datei"))["ok"])
        self.assertEqual({e["zustand"] for e in self.ein.liste()["eintraege"]}, {"gespeichert"})

    async def test_schreibfehler_der_platte_wird_nicht_als_gespeichert_gemeldet(self):
        with mock.patch("homie.eingang._stimmt", return_value=False), self.assertRaises(eingang.EingangFehler) as e:
            await self.ein.annehmen(Strom(b"x"), neu(), "datei")
        self.assertEqual((e.exception.status, self.db.alle("SELECT * FROM eingang")), (500, []))

    def absturz(self, k, stelle, was="annehmen"):
        """Lässt einen eigenen Prozess an einer Stelle hart enden – ohne Aufräumen, wie bei einem Stromausfall des Programms."""
        code = f"""
import asyncio, os, sys
from pathlib import Path
from homie import eingang
from homie.db import Datenbank
from tests.test_eingang import Strom
d = Path(sys.argv[1]); e = eingang.Eingang(Datenbank(d / "homie.sqlite"), d, 1024 ** 2, 0, 0)
aus = lambda *a, **k: os._exit(7)
{stelle}
if "{was}" == "annehmen": asyncio.run(e.annehmen(Strom(b"wichtig"), "{k}", "datei"))
else: e.endgueltig("{k}")
"""
        r = subprocess.run([sys.executable, "-c", code, str(self.daten)], cwd=Path(__file__).resolve().parent.parent, capture_output=True, env={**os.environ, "PYTHONPATH": "."})
        self.assertEqual(r.returncode, 7, r.stderr.decode()[-500:])

    async def test_absturz_an_jeder_stelle(self):
        # (Stelle, liegt das Element nach dem Neustart schon da?)
        for stelle, da in (("e._ablegen = aus", False), ("e._beschreiben = aus", False), ("eingang.os.link = aus", False),
                           ("eingang._ordner_sichern = aus", True), ("eingang._stimmt = aus", True)):
            with self.subTest(stelle):
                k = neu()
                self.absturz(k, stelle)
                self.ein.aufraeumen()
                self.assertEqual(list((self.daten / "eingang" / "tmp").iterdir()), [])
                self.assertEqual(k in {e["id"] for e in self.ein.liste()["eintraege"]}, da)
                self.assertTrue((await self.ein.annehmen(Strom(b"wichtig"), k, "datei"))["ok"])       # der Absender versucht es erneut
                self.assertEqual([e["zustand"] for e in self.ein.liste()["eintraege"] if e["id"] == k], ["gespeichert"])
                self.assertEqual(self.datei(k).read_bytes(), b"wichtig")

    async def test_absturz_beim_endgueltigen_loeschen(self):
        for stelle in ("e._fertig_loeschen = aus", "eingang._ordner_sichern = aus"):
            k = neu()
            await self.ein.annehmen(Strom(b"weg"), k, "datei")
            pfad = self.datei(k)
            self.ein.papierkorb(k, True)
            self.absturz(k, stelle, "endgueltig")
            self.ein.aufraeumen()
            self.assertFalse(pfad.exists())
            self.assertEqual(await self.ein.annehmen(Strom(b"weg"), k, "datei"), {"ok": True, "id": k, "geloescht": True})

    async def test_datei_ohne_eintrag_wird_aufgenommen(self):
        k = neu()
        await self.ein.annehmen(Strom(b"verwaist"), k, "datei")
        self.db.ausfuehren("DELETE FROM eingang")
        self.ein.aufraeumen()
        e = self.ein.liste()["eintraege"][0]
        self.assertEqual((e["id"], e["titel"], e["zustand"]), (k, "Ohne Angaben", "gespeichert"))
        self.assertEqual(self.ein.original(k)[0].read_bytes(), b"verwaist")


class Sicherung(unittest.IsolatedAsyncioTestCase):
    """Sichern in einen Ordner und Zurückspielen in ein leeres Homie, mit den echten Befehlen."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.ziel = self.t / "ziel"
        self.ziel.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def homie(self, daten, befehl):
        return ["env", f"HOMIE_DATA={self.t / daten}", sys.executable, "-m", "homie", befehl]

    def lauf(self, *a, **k):
        return subprocess.run([str(x) for x in a], cwd=Path(__file__).resolve().parent.parent, capture_output=True, **k)

    def holen(self, daten="alt"):
        r = self.lauf(sys.executable, "scripts/eingang-sicherung.py", "holen", self.ziel, "--", *self.homie(daten, "eingang-sichern"))
        return r.returncode, r.stdout.decode()

    async def test_sichern_und_zurueckspielen(self):
        db = Datenbank(self.t / "alt" / "homie.sqlite")
        ein = eingang.Eingang(db, self.t / "alt", 10 ** 8, 0, 0)
        inhalt = {neu(): secrets.token_bytes(n) for n in (3, 70_000, 3_000_000)}
        a, b, c = inhalt
        for k, i in inhalt.items():
            await ein.annehmen(Strom(i), k, "datei", name=f"Akte äöü {len(i)}.bin")
        ein.papierkorb(b, True)
        db.ausfuehren("UPDATE eingang SET weiter='beleg', weiter_stand='laeuft' WHERE id=?", (c,))
        self.assertEqual(self.holen()[0], 0)
        self.assertIn("0 neu, 3 schon da", self.holen()[1])
        self.assertEqual({p.name: p.read_bytes() for p in (self.ziel / "dateien").glob("*/*/*")}, inhalt)
        self.assertEqual([p.name for p in self.ziel.iterdir()].count("homie.sqlite"), 0)

        # in Homie beschädigt oder verschwunden: die heile Kopie bleibt
        pfad = lambda k: self.t / "alt" / "eingang" / db.eine("SELECT pfad FROM eingang WHERE id=?", (k,))["pfad"]
        pfad(a).write_bytes(b"xyz")
        ein.nachpruefen(aelter=-10)
        self.assertEqual(self.holen()[0], 0)
        # Kopie beschädigt (andere Größe): wird bemerkt und neu geholt
        next((self.ziel / "dateien").glob(f"*/*/{c}")).write_bytes(b"kaputt")
        self.assertIn("Kopie beschädigt", self.holen()[1])
        self.assertEqual({p.name: p.read_bytes() for p in (self.ziel / "dateien").glob("*/*/*") if "." not in p.name}, inhalt)

        # zurückspielen in ein leeres Homie, zweimal: beim zweiten Mal ist nichts mehr zu tun
        archiv = self.lauf(sys.executable, "scripts/eingang-sicherung.py", "tar", self.ziel).stdout
        for erwartet in ("3 neu, 0 repariert, 0 nicht", "0 neu, 0 repariert, 0 nicht"):
            r = self.lauf(*self.homie("neu", "eingang-zurueckspielen"), input=archiv)
            self.assertIn(erwartet, r.stdout.decode(), r.stderr.decode()[-300:])
        ndb = Datenbank(self.t / "neu" / "homie.sqlite")
        nein = eingang.Eingang(ndb, self.t / "neu", 10 ** 8, 0, 0)
        self.assertEqual({k: nein.original(k)[0].read_bytes() for k in inhalt}, inhalt)
        self.assertEqual({z["id"]: (z["titel"], z["geloescht"] > 0, z["weiter_stand"]) for z in ndb.alle("SELECT * FROM eingang")},
                         {a: ("Akte äöü 3.bin", False, ""), b: ("Akte äöü 70000.bin", True, ""), c: ("Akte äöü 3000000.bin", False, "unklar")})
        ndb.schliessen()

        # endgültig gelöscht: verschwindet auch aus der Kopie; ein plötzlich leeres Homie löscht dagegen nichts
        ein.endgueltig(b)
        self.assertEqual(self.holen()[0], 0)
        self.assertEqual({p.name for p in (self.ziel / "dateien").glob("*/*/*") if "." not in p.name}, {a, c})
        r, text = self.holen("leer")
        self.assertEqual((r, "in Homie verschwunden, Sicherung behalten" in text), (1, True))
        self.assertEqual({p.name for p in (self.ziel / "dateien").glob("*/*/*") if "." not in p.name}, {a, c})
        self.assertEqual({z["id"]: z["zustand"] for z in json.loads((self.ziel / "eingang.json").read_text())}, {a: "fehler", b: "endgueltig", c: "gespeichert"})
        self.assertEqual({oct(p.stat().st_mode & 0o077) for p in self.ziel.rglob("*")}, {"0o0"})       # für andere Konten nicht lesbar
        db.schliessen()

    async def fuellen(self, daten, *inhalte):
        db = Datenbank(self.t / daten / "homie.sqlite")
        ein = eingang.Eingang(db, self.t / daten, 10 ** 8, 0, 0)
        ids = [neu() for _ in inhalte]
        for k, i in zip(ids, inhalte):
            await ein.annehmen(Strom(i), k, "datei", name=i.decode() + ".txt")
        return db, ein, ids

    def kopien(self):
        return {p.name: p.read_bytes() for p in (self.ziel / "dateien").glob("*/*/*") if "." not in p.name}

    def spielen(self, daten):
        r = self.lauf(sys.executable, "scripts/eingang-sicherung.py", "tar", self.ziel)
        z = self.lauf(*self.homie(daten, "eingang-zurueckspielen"), input=r.stdout)
        return z.returncode, z.stdout.decode().strip()

    async def test_neu_angefangenes_homie_verdraengt_die_sicherung_nicht(self):
        db, _, (a, b) = await self.fuellen("alt", b"eins", b"zwei")
        self.holen()
        db.schliessen()
        ndb, nein, (c,) = await self.fuellen("neu", b"drei")
        r, text = self.holen("neu")
        self.assertEqual((r, self.kopien()), (1, {a: b"eins", b: b"zwei", c: b"drei"}), text)
        self.assertEqual(self.spielen("neu"), (0, "2 neu, 0 repariert, 0 nicht übernommen."))
        self.assertEqual({e["titel"] for e in nein.liste()["eintraege"]}, {"eins.txt", "zwei.txt", "drei.txt"})
        self.assertEqual(self.holen("neu")[0], 0)                                         # danach ist wieder alles in Ordnung
        ndb.schliessen()

    async def test_verlorene_datenbank_und_gekipptes_bit(self):
        db, ein, (a, b, c) = await self.fuellen("alt", b"eins", b"zwei", b"drei")
        db.ausfuehren("UPDATE eingang SET weiter='beleg', weiter_stand='fertig' WHERE id=?", (b,))
        ein.papierkorb(c, True)
        self.assertEqual(self.holen()[0], 0)
        ein.original(a)[0].write_bytes(b"eims")
        db.ausfuehren("DELETE FROM eingang")
        ein.aufraeumen()                                                                  # nimmt alle drei als „Ohne Angaben“ auf, auch die beschädigte
        for _ in range(2):
            r, text = self.holen()
            self.assertEqual((r, self.kopien()), (1, {a: b"eins", b: b"zwei", c: b"drei"}), text)
        self.assertEqual(self.spielen("alt"), (0, "0 neu, 3 repariert, 0 nicht übernommen."))
        self.assertEqual({z["id"]: (z["titel"], z["geloescht"] > 0, z["weiter_stand"], z["zustand"]) for z in db.alle("SELECT * FROM eingang")},
                         {a: ("eins.txt", False, "", "gespeichert"), b: ("zwei.txt", False, "fertig", "gespeichert"), c: ("drei.txt", True, "", "gespeichert")})
        self.assertEqual(ein.original(a)[0].read_bytes(), b"eins")
        self.assertEqual(self.holen()[0], 0)
        # die Prüfsumme selbst ist gekippt: die heile Kopie bleibt
        db.ausfuehren("UPDATE eingang SET sha256=? WHERE id=?", (sha(b"falsch"), a))
        self.assertEqual((self.holen()[0], self.kopien()[a]), (1, b"eins"))
        db.schliessen()

    async def test_zurueckspielen_repariert_und_laesst_heiles_in_ruhe(self):
        db, ein, (a, b, c, d) = await self.fuellen("alt", b"eins", b"zwei", b"drei", b"vier")
        self.holen()
        ein.original(a)[0].unlink()
        ein.original(b)[0].write_bytes(b"zwej")
        ein.nachpruefen(aelter=-10)
        db.ausfuehren("UPDATE eingang SET titel='umbenannt' WHERE id IN (?,?)", (b, c))
        ein.papierkorb(d, True)
        ein.endgueltig(d)
        self.assertEqual(self.spielen("alt"), (0, "0 neu, 2 repariert, 0 nicht übernommen."))
        self.assertEqual([ein.original(k)[0].read_bytes() for k in (a, b, c)], [b"eins", b"zwei", b"drei"])
        self.assertEqual({e["id"]: (e["titel"], e["zustand"]) for e in ein.liste()["eintraege"]},
                         {a: ("eins.txt", "gespeichert"), b: ("umbenannt", "gespeichert"), c: ("umbenannt", "gespeichert")})
        self.assertIsNone(ein.original(d))
        # hat die Sicherung selbst keine heile Kopie, meldet es das Zurückspielen
        ein.original(a)[0].unlink()
        next((self.ziel / "dateien").glob(f"*/*/{a}")).unlink()
        self.assertEqual(self.spielen("alt"), (1, "0 neu, 0 repariert, 1 nicht übernommen."))
        db.schliessen()

    async def test_unlesbare_datei_haelt_die_anderen_nicht_auf(self):
        db, ein, (a, b, c) = await self.fuellen("alt", b"eins", b"zwei", b"drei")
        ein.original(b)[0].chmod(0)
        try:
            for neue in ("2 neu", "0 neu, 2 schon da"):
                r, text = self.holen()
                self.assertEqual((r, neue in text, f"ohne heile Kopie: {b}" in text, set(self.kopien())), (1, True, True, {a, c}), text)
            # auch beim Start hält sie nichts auf, weder mit Eintrag noch ohne
            db.ausfuehren("UPDATE eingang SET zustand='uebertragung' WHERE id=?", (b,))
            ein.aufraeumen()
            self.assertEqual(db.eine("SELECT fehler FROM eingang WHERE id=?", (b,))["fehler"], eingang.UNLESBAR)
            db.ausfuehren("DELETE FROM eingang WHERE id=?", (b,))
            ein.aufraeumen()
        finally:
            for p in (self.t / "alt" / "eingang").glob("*/*/*"):
                p.chmod(0o600)
        db.schliessen()

        class Bricht:                                                                     # Lesefehler mitten in der Datei
            def read(self, n):
                raise OSError(5, "EIO")
        voll = eingang._Aufgefuellt(Bricht())
        self.assertEqual((voll.read(5), voll.kaputt), (bytes(5), True))

    async def test_beschaedigt_ohne_kopie_und_beschaedigte_liste_werden_gemeldet(self):
        db, ein, (a, b) = await self.fuellen("alt", b"eins", b"zwei")
        ein.original(a)[0].write_bytes(b"eims")
        ein.nachpruefen(aelter=-10)
        r, text = self.holen()
        self.assertEqual((r, f"ohne heile Kopie: {a}" in text), (1, True))
        ein.original(a)[0].write_bytes(b"eins")
        ein.nachpruefen(aelter=-10)
        self.assertEqual([self.holen()[0] for _ in range(2)], [0, 0])
        (self.ziel / "eingang.json").write_bytes(b"\xff" + (self.ziel / "eingang.json").read_bytes()[1:])
        archiv = self.lauf(sys.executable, "scripts/eingang-sicherung.py", "tar", self.ziel)
        self.assertEqual(archiv.returncode, 1)
        self.assertIn("2 neu", self.lauf(*self.homie("neu", "eingang-zurueckspielen"), input=archiv.stdout).stdout.decode())
        r, text = self.holen()
        self.assertEqual((r, "die vorige wurde genommen" in text, "2 schon da" in text), (1, True, True))
        self.assertEqual(self.holen()[0], 0)
        db.schliessen()

    async def test_abbruch_beim_holen_wird_gemeldet(self):
        for befehl in (["false"], ["sh", "-c", "head -c 700 /dev/urandom"], [sys.executable, "-c", "pass"]):
            r = self.lauf(sys.executable, "scripts/eingang-sicherung.py", "holen", self.ziel, "--", *befehl)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertFalse((self.ziel / "eingang.json").exists())


if __name__ == "__main__":
    unittest.main()
