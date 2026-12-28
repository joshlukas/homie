"""Die Einkaufsliste: maßgeblich ist eine Liste in Home Assistant (HOMIE_EINKAUF_LISTE, sonst todo.einkaufsliste).

Homie hält keinen eigenen Bestand. Das Handy schickt Schritte (eintragen, abhaken, zurückholen, umbenennen) und merkt sie sich
selbst, bis Homie sie bestätigt (static/einkauf.js) – so gehen auch Häkchen aus dem Funkloch nicht verloren. Geht nur die Bestätigung
verloren, kommt derselbe Schritt noch einmal. Damit er dann nicht überschreibt, was inzwischen geschehen ist, trägt jeder Schritt eine
Nummer, und Homie merkt sich, welche schon ausgeführt sind (Tabelle einkauf_schritt; nur Nummern, keine Texte).
Derselbe Text steht nur einmal offen auf der Liste, und Abgehaktes wird zurückgeholt statt neu angelegt. Die Liste kennt nur Text
und Häkchen, Mengen stehen also im Text.
Gelöscht wird in Home Assistant nie.
"""
from __future__ import annotations

import re
import time

from .aufgaben import AufgabenFehler, HaListe, ListeFehlt, _sauber

MAX_TEXT = 200
MAX_FOTO = 40_000_000
MAX_SCHRITTE = 100       # je Aufruf; das Handy schickt längere Reihen in mehreren
MERKEN = 90 * 86400     # so lange kann ein liegen gebliebenes Handy denselben Schritt noch einmal schicken
NUMMER = re.compile(r"[0-9A-Za-z:_-]{8,80}")
ARTEN = ("neu", "haken", "aendern")
# Mengen vorn oder hinten: „2 Milch“, „500 g Hackfleisch“, „Cola 1,5 l“, „6er Eier“, „3x Butter“
_ZAHL = r"\d+(?:[.,/]\d+)?"
_EINHEIT = r"(?:kg|g|gr|gramm|mg|l|liter|ml|cl|x|×|mal|st|stk|stück|pack|packung|packungen|pck|dose|dosen|flasche|flaschen|glas|gläser|becher|beutel|tüte|tüten|kiste|kisten|bund|netz|rolle|rollen|er|er-pack|-pack)"
MENGE = re.compile(rf"(?<![\w.,/-]){_ZAHL}\s*(?:{_EINHEIT}(?![\w-])\.?)?(?![\w/-])", re.I)


def schluessel(text: str) -> str:
    """Woran derselbe Eintrag zu erkennen ist: ohne Groß- und Kleinschreibung, überzählige Leerzeichen und Punkt am Ende."""
    return _sauber(text).casefold().rstrip(".,;")


def ware(text: str) -> str:
    """Der Eintrag ohne Menge – nur für den Hinweis „steht so ähnlich schon da“."""
    return " ".join(MENGE.sub(" ", schluessel(text)).split())


def pruefen(schritte) -> list[dict] | None:
    """Bringt die Schritte vom Handy in Form; None, wenn etwas daran nicht stimmt."""
    if not isinstance(schritte, list) or not 0 < len(schritte) <= MAX_SCHRITTE:
        return None
    sauber = lambda s: _sauber(str(s or "").encode("utf-8", "ignore").decode())      # halbe Emojis lassen sich nicht weitergeben
    aus = []
    for s in schritte:
        if not isinstance(s, dict) or s.get("art") not in ARTEN or not all(isinstance(s.get(k, ""), str) for k in ("nr", "id", "text", "neu")) or not NUMMER.fullmatch(s.get("nr", "")):
            return None
        text, neu = sauber(s.get("text")), sauber(s.get("neu"))
        # „haken“ und „aendern“ meinen etwas, das schon da ist: Der Text darf dort länger sein als das, was Homie selbst einträgt.
        if not text or len(text) > (MAX_TEXT if s["art"] == "neu" else 4000) or (s["art"] == "aendern" and not 0 < len(neu) <= MAX_TEXT) or len(s.get("id", "")) > 200:
            return None
        if s["art"] == "haken" and not isinstance(s.get("erledigt"), bool):
            return None
        aus.append({"nr": s["nr"], "art": s["art"], "id": s.get("id", ""), "text": text, "neu": neu, "erledigt": s.get("erledigt") is True})
    return aus


class Einkauf(HaListe):
    def __init__(self, db, zugang, liste: str):
        super().__init__(zugang, liste)
        self.db = db

    @staticmethod
    def _punkte(roh: list[dict]) -> list[dict]:
        return [{"id": str(p["uid"]), "text": str(p.get("summary") or ""), "erledigt": p.get("status") == "completed"} for p in roh if p.get("uid") and p.get("summary")]

    async def stand(self) -> dict:
        """da | fehlt: die Liste gibt es in Home Assistant nicht | gestoert: gerade nicht zu lesen."""
        try:
            s, basis = self._sitzung()
            async with s:
                return {"stand": "da", "grund": "", "punkte": self._punkte(await self._lesen(s, basis))}
        except AufgabenFehler as e:
            return {"stand": "fehlt" if isinstance(e, ListeFehlt) else "gestoert", "grund": str(e), "punkte": []}

    async def offen(self) -> int | None:
        """Anzahl für „Heute“; None, wenn sie sich nicht lesen lässt (was los ist, sagt die Seite der Einkaufsliste)."""
        if not self.liste or self.zugang() is None:
            return None
        d = await self.stand()
        return sum(not p["erledigt"] for p in d["punkte"]) if d["stand"] == "da" else None

    # ---------- schon ausgeführte Schritte ----------
    def _stand(self, nr: str) -> str:
        """"" = nie gesehen | „fertig“ | „neu“, „auf“ oder „sonst“: abgeschickt, Ausgang unbekannt."""
        z = self.db.eine("SELECT stand FROM einkauf_schritt WHERE nr=?", (nr,))
        return z["stand"] if z else ""

    def _vermerken(self, nr: str, stand: str) -> None:
        self.db.ausfuehren("INSERT OR REPLACE INTO einkauf_schritt (nr, stand, zeit) VALUES (?,?,?)", (nr, stand, int(time.time())))

    async def ausfuehren(self, schritte: list[dict]) -> dict:
        """Führt die Schritte der Reihe nach aus und liest nach jeder Änderung die Liste. Kommt ein AufgabenFehler, schickt der Absender
        alle noch einmal; was davon schon ausgeführt ist, wird dann übersprungen."""
        s, basis = self._sitzung()
        async with self.sperre, s:
            self.db.ausfuehren("DELETE FROM einkauf_schritt WHERE zeit<?", (int(time.time()) - MERKEN,))
            punkte, schon, aehnlich, abgelehnt = self._punkte(await self._lesen(s, basis)), [], [], []
            gleich = lambda text, ausser=None: [p for p in punkte if p is not ausser and schluessel(p["text"]) == schluessel(text)]

            async def senden(nr: str, vermerk: str, name: str, daten: dict, gelungen) -> None:
                nonlocal punkte
                self._vermerken(nr, vermerk)      # vor dem Senden: gilt auch, wenn die Antwort ausbleibt oder Homie mittendrin beendet wird
                await self._befehl(s, basis, name, daten)
                # Home Assistant meldet auch dann Erfolg, wenn es nichts getan hat. Darum zählt nur, was danach in der Liste steht.
                punkte = self._punkte(await self._lesen(s, basis))
                if not any(gelungen(p) for p in punkte):
                    raise AufgabenFehler("Home Assistant hat die Änderung nicht übernommen.")

            async def setzen(nr: str, p: dict, vermerk: str = "sonst", **neu) -> None:
                daten = {**({"rename": neu["text"]} if "text" in neu else {}), **({"status": "completed" if neu["erledigt"] else "needs_action"} if "erledigt" in neu else {})}
                soll = {**p, **neu}
                await senden(nr, vermerk, "update_item", {"item": p["id"], **daten},
                             lambda q: q["id"] == p["id"] and q["erledigt"] == soll["erledigt"] and _sauber(q["text"]) == _sauber(soll["text"]))

            async def eintragen(nr: str, text: str) -> None:
                da, vorher = gleich(text), self._stand(nr)
                if vorher == "neu" and da:        # der erste Versuch ist angekommen; ist es inzwischen abgehakt, bleibt es das
                    return
                if any(not p["erledigt"] for p in da):
                    if not vorher:
                        schon.append(text)
                    return
                aehnlich.extend({"text": text, "vorhanden": p["text"]} for p in punkte if not p["erledigt"] and ware(text) and ware(p["text"]) == ware(text))
                if da:
                    await setzen(nr, da[-1], "auf", erledigt=False)
                    return
                await senden(nr, "neu", "add_item", {"item": text}, lambda q: schluessel(q["text"]) == schluessel(text))

            async def einer(x: dict) -> None:
                nr, treffer = x["nr"], next((p for p in punkte if p["id"] and p["id"] == x["id"]), None)
                if x["art"] == "neu":
                    return await eintragen(nr, x["text"])
                if treffer is None:                                # ohne Netz eingetragen: Das Handy kennt die Nummer noch nicht
                    da = gleich(x["text"])
                    treffer = next((p for p in da if not p["erledigt"]), da[-1] if da else None)
                if x["art"] == "haken":
                    if treffer is not None and treffer["erledigt"] and not x["erledigt"] and any(not p["erledigt"] for p in gleich(treffer["text"], treffer)):
                        schon.append(treffer["text"])              # steht unter einer anderen Nummer schon offen da
                    elif treffer is not None and treffer["erledigt"] != x["erledigt"]:
                        await setzen(nr, treffer, erledigt=x["erledigt"])
                    elif treffer is None and not x["erledigt"]:    # inzwischen anderswo gelöscht, wird aber wieder gebraucht
                        await eintragen(nr, x["text"])
                elif treffer is None:
                    if not (self._stand(nr) and gleich(x["neu"])):      # sonst hat schon der erste Versuch umbenannt
                        await eintragen(nr, x["neu"])
                elif self._stand(nr) and schluessel(treffer["text"]) not in (schluessel(x["text"]), schluessel(x["neu"])):
                    return                                         # der erste Versuch hat umbenannt, danach jemand anders noch einmal
                elif any(not p["erledigt"] for p in gleich(x["neu"], treffer)):      # den neuen Text gibt es schon offen: nicht zweimal
                    schon.append(x["neu"])
                    if not treffer["erledigt"]:
                        await setzen(nr, treffer, erledigt=True)
                elif treffer["text"] != x["neu"]:
                    await setzen(nr, treffer, text=x["neu"])

            for x in schritte:
                if self._stand(x["nr"]) == "fertig":
                    continue
                try:
                    await einer(x)
                except AufgabenFehler as e:
                    if not e.abgelehnt:
                        raise
                    abgelehnt.append(x["neu"] or x["text"])        # geprüft und nicht angenommen: Wiederholen hilft nicht
                    self.db.ausfuehren("DELETE FROM einkauf_schritt WHERE nr=?", (x["nr"],))
                    continue
                self._vermerken(x["nr"], "fertig")
            return {"punkte": punkte, "schon": schon, "aehnlich": aehnlich, "abgelehnt": abgelehnt}
