"""Serverlage auf „Heute“: was gemeldet wird, was nicht, und das Stummschalten. Alle Namen und Werte sind erfunden."""
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from homie import lage  # noqa: E402
from test_plaene import Plaene as _Plaene, Rechner  # noqa: E402

GUT = [{"type": "node", "node": "knoten1", "status": "online"}, {"type": "qemu", "vmid": 7, "name": "archiv", "status": "running"},
       {"type": "qemu", "vmid": 8, "name": "vorlage", "status": "stopped", "template": 1}, {"type": "storage", "storage": "tank", "disk": 50, "maxdisk": 100}]


class Regeln(unittest.TestCase):
    def test_container(self):
        def c(name, zustand, status):
            return {"name": name, "zustand": zustand, "status": status}
        ruhig = [c("web", "running", "Up 2 days (healthy)"), c("nachtlauf", "exited", "Exited (0) 5 hours ago"), c("neu", "created", "Created")]
        self.assertEqual(lage.container_punkte(ruhig), [])
        texte = [p["text"] for p in lage.container_punkte(ruhig + [c("a", "exited", "Exited (1) 1 hour ago"), c("b", "restarting", "Restarting (1)"), c("d", "running", "Up 1 hour (unhealthy)")])]
        self.assertEqual(texte, ["Container a, b: mit Fehler beendet", "Container d: läuft, meldet aber Probleme"])

    def test_maschinen_und_speicher(self):
        punkte, knoten, text = lage.maschinen_punkte(GUT)
        self.assertEqual((punkte, knoten, text), ([], ["knoten1"], "1 Maschine"))
        schlecht = [{**GUT[0], "status": "offline"}, {**GUT[1], "status": "stopped"}, {**GUT[3], "disk": 91}]
        self.assertEqual([(p["ton"], p["text"]) for p in lage.maschinen_punkte(schlecht)[0]],
                         [("kritisch", "Rechner knoten1 ist nicht erreichbar"), ("kritisch", "Maschine archiv ist aus"), ("achtung", "Speicher tank ist zu über 90 % voll")])
        self.assertEqual(lage.maschinen_punkte([{**GUT[3], "disk": 91}])[0][0]["id"], lage.maschinen_punkte([{**GUT[3], "disk": 93}])[0][0]["id"])


class LageRechner(Rechner):
    """Ein nachgestelltes Proxmox, dessen Antworten der Test je Weg vorgibt."""
    wege: dict = {}

    def lesen(self, pfad):
        return self.wege[pfad] if pfad in self.wege else super().lesen(pfad)


class Ablauf(_Plaene):
    async def asyncSetUp(self):
        with mock.patch("test_plaene.Rechner", LageRechner):
            await super().asyncSetUp()
        self.r.wege = {"/cluster/resources": GUT, "/nodes/knoten1/disks/zfs": [{"name": "tank", "health": "ONLINE"}], "/nodes/knoten1/disks/zfs/tank": {"errors": "No known data errors"},
                       "/nodes/knoten1/disks/list": [{"model": "SSD A", "health": "PASSED"}], "/nodes/knoten1/tasks": [{"endtime": 1800000000, "status": "OK"}]}

    async def lage(self):
        self.app_lage.roh, self.app_lage.stand_selten = None, 0.0      # sofort neu lesen statt auf den Zwischenspeicher zu warten
        return await (await self.c.get("/api/lage")).json()

    @property
    def app_lage(self):
        from homie.server import K_LAGE
        return self.app[K_LAGE]

    async def test_lage_und_stummschalten(self):
        with mock.patch("homie.lage.asyncio.sleep", mock.AsyncMock()):
            l = await self.lage()
            self.assertEqual((l["da"], l["punkte"], l["bekannt"], l["gut"]), (True, [], [], "1 Maschine"))
            self.r.wege["/nodes/knoten1/disks/zfs/tank"] = {"errors": "4 data errors, use '-v' for a list"}
            l = await self.lage()
            self.assertEqual([(p["ton"], p["text"]) for p in l["punkte"]], [("achtung", "Speicherverbund tank meldet 4 Datenfehler")])
            kopf = {"X-Homie-CSRF": self.csrf}
            self.assertEqual((await self.c.post("/api/lage/bekannt", json={"id": l["punkte"][0]["id"]})).status, 403)
            self.assertEqual((await self.c.post("/api/lage/bekannt", json={"id": "erfunden"}, headers=kopf)).status, 404)
            self.assertEqual((await self.c.post("/api/lage/bekannt", json={"id": l["punkte"][0]["id"]}, headers=kopf)).status, 200)
            stumm = {"punkte": [], "bekannt": ["Speicherverbund tank meldet 4 Datenfehler"]}
            self.assertEqual({k: v for k, v in (await self.lage()).items() if k in stumm}, stumm)
            self.assertIn("meldet 4 Datenfehler", await (await self.c.get("/blueprint/dienste")).text())     # dort steht auch Bekanntes
            # Proxmox kurz nicht lesbar: Bekanntes bleibt bekannt
            self.r.wege["/nodes/knoten1/disks/zfs/tank"] = None
            self.assertEqual({k: v for k, v in (await self.lage()).items() if k in stumm}, stumm)
            self.r.wege["/cluster/resources"] = None
            self.assertEqual([p["ton"] for p in (await self.lage())["punkte"]], ["kritisch"])
            # mehr Fehler als bekannt: meldet sich wieder
            self.r.wege["/cluster/resources"], self.r.wege["/nodes/knoten1/disks/zfs/tank"] = GUT, {"errors": "5 data errors, use '-v' for a list"}
            self.assertEqual([p["text"] for p in (await self.lage())["punkte"]], ["Speicherverbund tank meldet 5 Datenfehler"])
            # der alte Stand ist damit vergessen; tritt er neu auf, wird er wieder gemeldet
            self.r.wege["/nodes/knoten1/disks/zfs/tank"] = {"errors": "4 data errors, use '-v' for a list"}
            self.assertEqual(len((await self.lage())["punkte"]), 1)
            self.r.wege.update({"/nodes/knoten1/disks/zfs": [{"name": "tank", "health": "DEGRADED"}], "/nodes/knoten1/disks/list": [{"model": "SSD A", "health": "FAILED"}],
                                "/nodes/knoten1/tasks": [{"endtime": 1800000000, "status": "job errors"}, {"endtime": 1700000000, "status": "OK"}]})
            texte = " | ".join(p["text"] for p in (await self.lage())["punkte"])
            for erwartet in ("nicht normal (DEGRADED)", "SSD A meldet einen Defekt", "ist fehlgeschlagen"):
                self.assertIn(erwartet, texte)

    async def test_dienst_antwortet_nicht(self):
        from homie.server import K_DB
        self.app[K_DB].ausfuehren("INSERT INTO dienst (art, name, adresse, zustand, gefunden, details) VALUES ('medien','Abgeschaltet','http://127.0.0.1:1','gefunden',0,'{\"quelle\": \"hand\"}')")
        with mock.patch("homie.lage.asyncio.sleep", mock.AsyncMock()):
            self.assertEqual([p["text"] for p in (await self.lage())["punkte"]], ["Abgeschaltet antwortet nicht"])
        self.c.session.cookie_jar.clear()
        self.assertEqual((await self.c.get("/api/lage")).status, 401)


# Nur die eigenen Fälle: die geerbten laufen schon in test_plaene.py
for _name in [n for n in dir(_Plaene) if n.startswith("test_")]:
    setattr(Ablauf, _name, None)
del _Plaene

if __name__ == "__main__":
    unittest.main()
