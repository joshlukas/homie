"""Die gemeinsame Aufgabenliste: maßgeblich ist eine Liste in Home Assistant (HOMIE_AUFGABEN_LISTE, sonst todo.aufgaben).

Homie liest sie für „Heute“, hakt ab und trägt Neues ein – selbst Angelegtes und Aufgaben des Notiz-Assistenten.
Neues wird immer zuerst in Homies Datenbank festgehalten und erst danach übertragen: Fällt Home Assistant aus, wartet
es dort sichtbar und wird nachgetragen. Home Assistant kennt beim Eintragen keine eigene Nummer und meldet auch dann
Erfolg, wenn es die Liste nicht gibt. Darum trägt jede Aufgabe eine kurze Marke in der Beschreibung (#…), und als
übertragen gilt sie erst, wenn die Marke in der Liste wieder zu lesen ist. So entsteht auch beim zweiten Versuch nichts doppelt.
Gelöscht wird in Home Assistant nie: „Verwerfen“ setzt auf erledigt und vermerkt es in der Beschreibung.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import re
import time

import aiohttp

from .tag import zone

MARKE = re.compile(r"[0-9a-f]{32}")
LISTE = re.compile(r"todo\.[a-z0-9_]{1,200}")
MAX_AUFGABEN = 100       # je Aufnahme
MAX_TITEL = 200          # längere Texte stehen ganz in der Beschreibung
WARTEN, WARTEN_SCHREIBEN = aiohttp.ClientTimeout(total=8), aiohttp.ClientTimeout(total=15)
ABSTAND = 180            # Home Assistant führt einen Auftrag auch nach einem Verbindungsabbruch zu Ende: so lange nicht noch einmal senden


class AufgabenFehler(Exception):
    """Mit verständlichem Grund. abgelehnt: Home Assistant hat genau diesen Auftrag geprüft und nicht angenommen."""

    def __init__(self, text: str, abgelehnt: bool = False):
        super().__init__(text)
        self.abgelehnt = abgelehnt


class ListeFehlt(AufgabenFehler):
    pass


def _sauber(s) -> str:
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", str(s or "")).split())


def _tag(s) -> str:
    """JJJJ-MM-TT, wenn es ein echtes Datum ist, sonst leer."""
    try:
        return dt.date.fromisoformat(s).isoformat() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or "") else ""
    except (TypeError, ValueError):
        return ""


def _kurz(kennung: str) -> str:
    return "#" + hashlib.sha256(kennung.encode()).hexdigest()[:12]


class HaListe:
    """Zugang zu einer To-do-Liste in Home Assistant; gemeinsam genutzt von der Aufgabenliste und der Einkaufsliste (einkauf.py)."""

    def __init__(self, zugang, liste: str):
        """zugang: Funktion, die (Adresse, {"token": …}) von Home Assistant liefert oder None."""
        self.zugang, self.liste = zugang, liste if LISTE.fullmatch(liste) else ""
        self.sperre = asyncio.Lock()       # es schreibt immer nur einer: sonst könnten zwei Versuche dasselbe eintragen

    def _sitzung(self) -> tuple[aiohttp.ClientSession, str]:
        z = self.zugang()
        if z is None:
            raise AufgabenFehler("Home Assistant ist nicht verbunden.")
        return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False), timeout=WARTEN,
                                     headers={"Authorization": f"Bearer {z[1]['token']}"}), z[0].rstrip("/")

    async def _befehl(self, s, basis: str, name: str, daten: dict) -> dict:
        try:
            async with s.post(f"{basis}/api/services/todo/{name}" + ("?return_response" if name == "get_items" else ""),
                              json={"entity_id": self.liste, **daten}, allow_redirects=False, timeout=WARTEN if name == "get_items" else WARTEN_SCHREIBEN) as r:
                if r.status == 200:
                    antwort = await r.json(content_type=None)
                    return antwort if isinstance(antwort, dict) else {}
                status = r.status
            if status in (401, 403):
                raise AufgabenFehler("Home Assistant lässt es nicht zu (Konto ohne Schreibrecht oder ungültiger Schlüssel).")
            if name == "get_items":
                async with s.get(f"{basis}/api/states/{self.liste}", allow_redirects=False) as r:
                    if r.status == 404:
                        raise ListeFehlt(f"Die Liste {self.liste} gibt es in Home Assistant nicht.")
            raise AufgabenFehler(f"Home Assistant meldet Fehler {status}.", abgelehnt=status == 400)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            raise AufgabenFehler("Home Assistant ist gerade nicht erreichbar.") from None

    async def _lesen(self, s, basis: str, nur_offene: bool = False) -> list[dict]:
        antwort = await self._befehl(s, basis, "get_items", {"status": ["needs_action"]} if nur_offene else {})
        try:
            punkte = antwort["service_response"][self.liste]["items"]
            return [p for p in punkte if isinstance(p, dict)]
        except (KeyError, TypeError):
            raise AufgabenFehler("Home Assistant antwortet unerwartet.") from None


class Aufgaben(HaListe):
    def __init__(self, db, zugang, liste: str):
        super().__init__(zugang, liste)
        self.db = db

    # ---------- für „Heute“ ----------
    def wartend(self) -> list[dict]:
        return [dict(z) for z in self.db.alle("SELECT * FROM aufgabe WHERE uebertragen=0 ORDER BY angelegt, rowid")]

    async def stand(self) -> dict:
        """da: Liste gelesen | fehlt: es gab hier noch nie eine (Homie zeigt dann wie früher die Aufgaben des Assistenten) | gestoert."""
        gelesen = self.db.eine("SELECT wert FROM merk WHERE name='aufgabenliste'")
        aus = {"stand": "da", "grund": "", "punkte": [],
               "wartend": [{"text": z["text"], "faellig": z["faellig"], "fehler": z["fehler"]} for z in self.wartend()],
               "angenommen": [z["kennung"] for z in self.db.alle("SELECT DISTINCT kennung FROM aufgabe WHERE angelegt > ?", (int(time.time()) - 400 * 86400,))]}
        if not self.liste or self.zugang() is None:
            return {**aus, "stand": "fehlt"}
        try:
            s, basis = self._sitzung()
            async with s:
                punkte = await self._lesen(s, basis, nur_offene=True)
            if not gelesen or gelesen["wert"] != self.liste:
                self.db.ausfuehren("INSERT OR REPLACE INTO merk (name, wert) VALUES ('aufgabenliste', ?)", (self.liste,))
            for p in punkte:
                faellig = str(p.get("due") or "")
                aus["punkte"].append({"id": f"ha:{p['uid']}" if p.get("uid") else "", "text": str(p.get("summary") or "(ohne Text)"),
                                      "faellig": faellig[:10], "uhrzeit": faellig[11:16] if len(faellig) > 10 else ""})
        except ListeFehlt as e:
            # Umbenannt, gelöscht oder nach einem Neustart noch nicht geladen: Eine Liste, die es schon gab, verschwindet nicht still.
            aus.update(stand="gestoert", grund=str(e)) if gelesen and gelesen["wert"] == self.liste else aus.update(stand="fehlt")
        except AufgabenFehler as e:
            aus.update(stand="gestoert", grund=str(e))
        return aus

    async def entscheiden(self, uid: str, erledigt: bool) -> None:
        """Abhaken oder verwerfen. Beides setzt auf erledigt; Verworfenes bekommt einen Vermerk, damit es nachvollziehbar bleibt."""
        s, basis = self._sitzung()
        async with self.sperre, s:
            punkt = next((p for p in await self._lesen(s, basis) if p.get("uid") == uid), None)
            if punkt is None:
                raise AufgabenFehler("Diese Aufgabe gibt es in Home Assistant nicht mehr.")
            if punkt.get("status") == "completed":
                return
            daten = {"item": uid, "status": "completed"}
            if not erledigt:
                vermerk = f"Verworfen am {dt.datetime.now(zone()):%d.%m.%Y}"
                daten["description"] = " · ".join(t for t in (punkt.get("description"), vermerk) if t)
            await self._befehl(s, basis, "update_item", daten)

    # ---------- Neues ----------
    def annehmen(self, quelle: str, kennung: str, aufgaben: list[dict], aufnahme: str = "") -> int:
        """Hält Aufgaben fest (in einem Zug: alle oder keine). Dieselbe Kennung noch einmal ändert nichts.

        kennung: 32 Hexzeichen, für dieselbe Lieferung immer gleich. Kommt eine Aufnahme gleichen Namens mit anderem Inhalt
        (erst halb hochgeladen, dann ganz), zählen nur Aufgaben, die es von ihr noch nicht gibt. Verglichen werden Text und Fälligkeit, und nur einen Tag lang:
        Ein Dateiname kann später für etwas Neues wiederkommen."""
        if self.db.eine("SELECT 1 FROM aufgabe WHERE kennung=?", (kennung,)):
            return 0
        bekannt = {z["pruefwert"] for z in self.db.alle("SELECT pruefwert FROM aufgabe WHERE aufnahme=? AND angelegt>?", (aufnahme, int(time.time()) - 86400))} if aufnahme else set()
        heute, werte, zeilen = f"{dt.datetime.now(zone()):%d.%m.%Y}", [], 0
        for i, a in enumerate(aufgaben):
            text, roh = _sauber(a.get("text"))[:4000], _sauber(a.get("faellig"))[:60]
            pruefwert = hashlib.sha256(f"{text.casefold()}\n{roh}".encode()).hexdigest()
            if not text or pruefwert in bekannt:
                continue
            bekannt.add(pruefwert)
            faellig, nr = _tag(roh), f"{kennung}:{i}"
            notiz = " · ".join(t for t in (text if len(text) > MAX_TITEL else "", f"Fällig laut Notiz: {roh}" if roh and not faellig else "",
                                           f"{'Eingesprochen' if quelle == 'notiz' else 'In Homie angelegt'} am {heute}", _kurz(nr)) if t)
            werte += [nr, kennung, aufnahme, pruefwert, text, faellig, notiz, int(time.time())]
            zeilen += 1
        if zeilen:
            self.db.ausfuehren("INSERT INTO aufgabe (id,kennung,aufnahme,pruefwert,text,faellig,notiz,angelegt) VALUES " + ",".join(["(?,?,?,?,?,?,?,?)"] * zeilen), tuple(werte))
        return zeilen

    async def uebertragen(self) -> None:
        """Trägt alles Wartende in Home Assistant ein. Was nicht klappt, bleibt mit Grund stehen."""
        async with self.sperre:
            offen = self.wartend()
            if not offen:
                return
            try:
                s, basis = self._sitzung()
                async with s:
                    offen = self._abgleichen(offen, await self._lesen(s, basis))
                    if not offen:
                        return
                    gruende: dict[str, str] = {}
                    for z in offen:
                        if time.time() - z["versucht"] < ABSTAND:
                            gruende[z["id"]] = z["fehler"]
                            continue
                        self._versucht(z, int(time.time()))      # vor dem Senden: gilt auch, wenn Homie mittendrin beendet wird
                        titel = z["text"] if len(z["text"]) <= MAX_TITEL else z["text"][:MAX_TITEL - 1].rstrip() + "…"
                        try:
                            await self._befehl(s, basis, "add_item", {"item": titel, "description": z["notiz"], **({"due_date": z["faellig"]} if z["faellig"] else {})})
                        except AufgabenFehler as e:
                            if not e.abgelehnt:
                                raise
                            self._versucht(z, 0)                 # geprüft und abgelehnt: da kommt nichts mehr nach
                            gruende[z["id"]] = str(e)
                    for z in self._abgleichen(offen, await self._lesen(s, basis)):
                        self._grund(z, gruende.get(z["id"], "Home Assistant hat die Aufgabe nicht übernommen."))
            except AufgabenFehler as e:
                for z in self.wartend():
                    self._grund(z, str(e))

    def _abgleichen(self, offen: list[dict], punkte: list[dict]) -> list[dict]:
        """Hakt ab, was in der Liste schon zu lesen ist (auch Erledigtes), und gibt den Rest zurück."""
        marken = {m for p in punkte for m in re.findall(r"#[0-9a-f]{12}", str(p.get("description") or ""))}
        rest = []
        for z in offen:
            if _kurz(z["id"]) in marken:
                self.db.ausfuehren("UPDATE aufgabe SET uebertragen=1, fehler='', text='', notiz='' WHERE id=?", (z["id"],))
            else:
                rest.append(z)
        return rest

    def _versucht(self, z: dict, wann: int) -> None:
        self.db.ausfuehren("UPDATE aufgabe SET versucht=? WHERE id=?", (wann, z["id"]))

    def _grund(self, z: dict, text: str) -> None:
        self.db.ausfuehren("UPDATE aufgabe SET fehler=? WHERE id=?", (text, z["id"]))
