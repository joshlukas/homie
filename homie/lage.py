"""Die Serverlage für „Heute“: Läuft alles, oder braucht etwas Aufmerksamkeit?

Gelesen wird, was Homie ohnehin lesen darf: ob die gefundenen Dienste antworten, welche Container Docker kennt und –
falls verbunden – was Proxmox über Maschinen, Speicher, Platten und Sicherungen sagt. Es wird nichts verändert.
Heraus kommen wenige „Punkte“ mit einem Satz; ist alles in Ordnung, gibt es keinen. Einen bekannten Punkt kann der
Nutzer stummschalten. Er meldet sich wieder, sobald sich sein Satz ändert oder er nach einer Besserung neu auftritt.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import re
import time

import aiohttp

from . import proxmox
from .db import Datenbank
from .erkundung import docker_lesen
from .tag import zone

FRISCH = 50               # Sekunden, die eine Lage wiederverwendet wird
SELTEN = 600              # Platten, Speicherverbünde und Sicherungen ändern sich langsam und kosten Proxmox mehr
VOLL, SEHR_VOLL = 90, 95  # Prozent


async def erreichbar(sitzung: aiohttp.ClientSession, adresse: str) -> tuple[bool, int]:
    """Antwortet der Dienst überhaupt (auch eine Anmeldeseite zählt)? Dazu die Dauer in Millisekunden."""
    beginn = time.monotonic()
    try:
        async with sitzung.get(adresse, allow_redirects=False):
            return True, int((time.monotonic() - beginn) * 1000)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return False, 0


def pruefsitzung(warten: float = 3) -> aiohttp.ClientSession:
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False, limit=30), timeout=aiohttp.ClientTimeout(total=warten))


def _namen(namen: list[str]) -> str:
    vorn = namen[:3]
    mehr = len(namen) - len(vorn)
    return ", ".join(vorn) + (f" und {mehr} weitere" if mehr else "")


def _punkt(quelle: str, ton: str, text: str) -> dict:
    return {"id": hashlib.sha256(text.encode()).hexdigest()[:16], "quelle": quelle, "ton": ton, "text": text}


async def _dienste(karten: list[dict]) -> tuple[list[dict], str]:
    async with pruefsitzung() as s:
        da = [ok for ok, _ in await asyncio.gather(*(erreichbar(s, k["adresse"]) for k in karten))]
    weg = [k for k, ok in zip(karten, da) if not ok]
    if weg:             # ein einzelner Aussetzer ist noch keine Störung: kurz warten und mit mehr Geduld noch einmal fragen
        await asyncio.sleep(1)
        async with pruefsitzung(6) as s:
            da = [ok for ok, _ in await asyncio.gather(*(erreichbar(s, k["adresse"]) for k in weg))]
        weg = [k for k, ok in zip(weg, da) if not ok]
    punkte = [_punkt("dienste", "kritisch", f"{_namen(sorted(k['name'] for k in weg))} antwort{'et' if len(weg) == 1 else 'en'} nicht")] if weg else []
    return punkte, f"{len(karten)} Dienste" if len(karten) != 1 else "1 Dienst"


def container_punkte(container: list[dict]) -> list[dict]:
    """Ein mit 0 beendeter Container ist fertig (z. B. eine nächtliche Aufgabe), jeder andere Ausstieg ist eine Störung."""
    kaputt, krank = [], []
    for c in container:
        ende = re.match(r"Exited \((\d+)\)", c.get("status", ""))
        if c["zustand"] in ("restarting", "dead") or (ende and ende[1] != "0"):
            kaputt.append(c["name"])
        elif "(unhealthy)" in c.get("status", ""):
            krank.append(c["name"])
    return ([_punkt("docker", "kritisch", f"Container {_namen(kaputt)}: mit Fehler beendet")] if kaputt else []) \
        + ([_punkt("docker", "achtung", f"Container {_namen(krank)}: läuft, meldet aber Probleme")] if krank else [])


def maschinen_punkte(roh: list[dict]) -> tuple[list[dict], list[str], str]:
    """Aus /cluster/resources: Punkte, die Namen der laufenden Rechner und eine Zusammenfassung."""
    punkte, gaeste = [], [x for x in roh if x.get("type") in ("qemu", "lxc") and not x.get("template")]
    knoten = [x for x in roh if x.get("type") == "node"]
    for x in knoten:
        if x.get("status") != "online":
            punkte.append(_punkt("proxmox", "kritisch", f"Rechner {x.get('node')} ist nicht erreichbar"))
    aus = sorted(x.get("name") or f"Nr. {x.get('vmid')}" for x in gaeste if x.get("status") != "running")
    if aus:
        punkte.append(_punkt("proxmox", "kritisch", f"Maschine {_namen(aus)} ist aus" if len(aus) == 1 else f"Maschinen aus: {_namen(aus)}"))
    for x in sorted((x for x in roh if x.get("type") == "storage" and x.get("maxdisk")), key=lambda x: x.get("storage", "")):
        # in Stufen, damit ein stummgeschalteter Punkt nicht mit jedem Prozent wiederkommt
        anteil = 100 * (x.get("disk") or 0) / x["maxdisk"]
        if anteil >= VOLL:
            punkte.append(_punkt("proxmox", "kritisch" if anteil >= SEHR_VOLL else "achtung", f"Speicher {x.get('storage')} ist zu über {SEHR_VOLL if anteil >= SEHR_VOLL else VOLL} % voll"))
    return punkte, [x["node"] for x in knoten if x.get("status") == "online"], f"{len(gaeste)} Maschinen" if len(gaeste) != 1 else "1 Maschine"


async def _selten(s: aiohttp.ClientSession, basis: str, knoten: list[str]) -> dict[str, list[dict] | None]:
    """Je Quelle ihre Punkte – oder None, wenn sie gerade nicht (oder mangels Recht nie) lesbar war."""
    aus: dict[str, list[dict] | None] = {"verbund": [], "platten": [], "sicherung": []}

    async def lies(quelle: str, pfad: str):
        daten = await proxmox.holen(s, basis, pfad, False)
        if daten is None:
            aus[quelle] = None
        return daten or []

    def melde(quelle: str, ton: str, text: str) -> None:
        if aus[quelle] is not None:
            aus[quelle].append(_punkt(quelle, ton, text))

    for k in knoten:
        for v in await lies("verbund", f"/nodes/{k}/disks/zfs"):
            name = v.get("name", "")
            if v.get("health") not in (None, "ONLINE"):
                melde("verbund", "kritisch", f"Speicherverbund {name} arbeitet nicht normal ({v['health']})")
            fehler = str(dict(await lies("verbund", f"/nodes/{k}/disks/zfs/{name}")).get("errors") or "")
            zahl = re.match(r"(\d+) data errors?", fehler)
            if zahl or (fehler and "No known data errors" not in fehler):
                melde("verbund", "achtung", f"Speicherverbund {name} meldet {zahl[1] + ' ' if zahl else ''}Datenfehler")
        for p in await lies("platten", f"/nodes/{k}/disks/list"):
            if p.get("health") and str(p["health"]).upper() not in ("PASSED", "OK", "UNKNOWN"):
                melde("platten", "kritisch", f"Platte {p.get('model') or p.get('devpath')} meldet einen Defekt")
        laeufe = [t for t in await lies("sicherung", f"/nodes/{k}/tasks?typefilter=vzdump&limit=10") if t.get("endtime")]
        if laeufe:
            letzter = max(laeufe, key=lambda t: t["endtime"])
            if not str(letzter.get("status", "")).startswith(("OK", "WARNINGS")):
                tag = dt.datetime.fromtimestamp(letzter["endtime"], zone())
                melde("sicherung", "kritisch", f"Sicherung vom {tag.day}.{tag.month}. ist fehlgeschlagen")
    return aus


class Lage:
    def __init__(self, db: Datenbank):
        self.db, self.schloss = db, asyncio.Lock()
        self.stand, self.roh = 0.0, None
        self.stand_selten, self.selten, self.selten_gelesen = 0.0, {}, set()

    async def _proxmox(self, zugang, versuch: int = 1) -> tuple[list[dict], set[str], str]:
        basis, schluessel = zugang
        langsam = lambda: [p for liste in self.selten.values() for p in liste]
        try:
            async with proxmox.sitzung(schluessel["token-id"], schluessel["token"]) as s:
                punkte, knoten, text = maschinen_punkte(await proxmox.holen(s, basis, "/cluster/resources") or [])
                if not self.stand_selten or time.monotonic() - self.stand_selten > SELTEN:
                    neu = {q: liste for q, liste in (await _selten(s, basis, knoten)).items() if liste is not None}
                    self.selten.update(neu)      # was gerade nicht lesbar war, behält seinen letzten Stand
                    self.selten_gelesen, self.stand_selten = set(neu), time.monotonic()
                return punkte + langsam(), {"proxmox"} | self.selten_gelesen, text
        except proxmox.ProxmoxFehler as e:
            if versuch == 1:
                await asyncio.sleep(1)
                return await self._proxmox(zugang, 2)
            return [_punkt("zugang", "kritisch", str(e).split(". ")[0].rstrip("."))] + langsam(), set(), ""

    async def _lesen(self, karten: list[dict], docker_url: str, zugang) -> dict:
        async def nichts():
            return None
        dienste, docker, virt = await asyncio.gather(_dienste(karten) if karten else nichts(), docker_lesen(docker_url), self._proxmox(zugang) if zugang else nichts())
        punkte, gelesen, gut = [], {"zugang"}, []
        if virt:
            punkte += virt[0]
            gelesen |= virt[1]
            gut += [virt[2]] if virt[2] else []
        if dienste:
            punkte += dienste[0]
            gelesen.add("dienste")
            gut.append(dienste[1])
        if docker[0] == "bereit":
            punkte += container_punkte(docker[1])
            gelesen.add("docker")
            gut.append(f"{len(docker[1])} Container")
        punkte.sort(key=lambda p: p["ton"] != "kritisch")
        # Was sich gebessert hat, ist nicht länger „bekannt“ – aber nur, wenn die Quelle auch wirklich gelesen wurde.
        da = {p["id"] for p in punkte}
        for z in self.db.alle("SELECT name, wert FROM merk WHERE name LIKE 'lage:%'"):
            if z["wert"] in gelesen and z["name"].split(":", 1)[1] not in da:
                self.db.ausfuehren("DELETE FROM merk WHERE name = ?", (z["name"],))
        return {"punkte": punkte, "gut": gut}

    async def holen(self, karten: list[dict], docker_url: str, zugang) -> dict:
        async with self.schloss:
            if self.roh is None or time.monotonic() - self.stand > FRISCH:
                self.roh, self.stand = await self._lesen(karten, docker_url, zugang), time.monotonic()
            roh = self.roh
        bekannt = {z["name"].split(":", 1)[1] for z in self.db.alle("SELECT name FROM merk WHERE name LIKE 'lage:%'")}
        offen = [p for p in roh["punkte"] if p["id"] not in bekannt]
        return {"da": bool(roh["gut"] or roh["punkte"]), "punkte": [{k: p[k] for k in ("id", "ton", "text")} for p in offen],
                "bekannt": [p["text"] for p in roh["punkte"] if p["id"] in bekannt], "gut": " · ".join(roh["gut"]),
                "server": [p["text"] for p in roh["punkte"] if p["quelle"] != "dienste"]}

    def stumm(self, kennung: str) -> bool:
        """„Weiß ich“: den Punkt nicht mehr melden, bis er sich ändert. Nur für Punkte, die gerade bestehen."""
        p = next((p for p in (self.roh or {}).get("punkte", []) if p["id"] == kennung), None)
        if p:
            self.db.ausfuehren("INSERT OR REPLACE INTO merk (name, wert) VALUES (?, ?)", (f"lage:{kennung}", p["quelle"]))
        return bool(p)
