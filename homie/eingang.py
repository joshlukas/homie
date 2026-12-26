"""Eingang: nimmt Texte, Links und Dateien an und bewahrt das Original unverändert auf. Keine KI, kein Abruf von Links.

Ein Element gilt erst als gespeichert, wenn Datei und Eintrag auf der Platte sind und die Datei nach dem Schreiben
noch einmal gelesen wurde. Reihenfolge: .part schreiben → Eintrag „uebertragung“ → an den Platz legen → „gespeichert“.
Bricht das irgendwo ab, räumt der nächste Start auf (aufraeumen), ohne Fertiges zu verlieren.

Zustände: uebertragung | gespeichert | fehler | loeschen | endgueltig. Im Papierkorb liegt, was „geloescht“ > 0 hat.

Weitergabe: Auf Wunsch bekommt der Notiz-Assistent eine Kopie (als Notiz oder Beleg), nie bevor das Original gespeichert ist.
Er kann daraus Buchungen machen. Darum wird nur von selbst übergeben, was sicher noch nie unterwegs war („wartet“); ist
unklar, ob eine Übergabe ankam, entscheidet der Mensch."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import tarfile
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .db import Datenbank

UUID4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
SHA = re.compile(r"[0-9a-f]{64}")
MIME = re.compile(r"[a-z0-9][a-z0-9.+-]{0,60}/[a-z0-9][a-z0-9.+-]{0,100}")
ARTEN = ("text", "link", "datei")
QUELLEN = ("teilen", "ziehen", "einfuegen", "auswahl")
ZIELE = ("notiz", "beleg")
KLEIN = 1024 * 1024                  # Text bis zu dieser Größe darf auch noch auf eine fast volle Platte
GLEICHZEITIG = 3
STILLSTAND = 60                      # Sekunden ohne neue Daten, dann wird abgebrochen
FEHLT, VERAENDERT = "Die Datei fehlt auf dem Server.", "Die Datei hat sich auf dem Server verändert."
UNLESBAR = "Die Datei lässt sich gerade nicht lesen."


class EingangFehler(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


def sauberer_name(roh: str) -> str:
    """Dateiname nur zum Anzeigen und Herunterladen: ohne Steuer- und Richtungszeichen, ohne Pfad. Gespeichert wird unter der Kennung."""
    name = "".join(z for z in roh if unicodedata.category(z) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))
    name = re.split(r"[/\\]", name)[-1].strip().strip(".").strip()
    if len(name) > 180:
        stamm, punkt, endung = name.rpartition(".")
        name = f"{stamm[:180 - len(endung) - 1]}.{endung}" if punkt and len(endung) <= 12 else name[:180]
    return name


def sauberer_titel(roh: str) -> str:
    """Titel zu einem Text oder Link: ein Schrägstrich gehört hier dazu, anders als beim Dateinamen."""
    return " ".join("".join(z if unicodedata.category(z) not in ("Cc", "Cf", "Cs", "Zl", "Zp") else " " for z in roh).split())[:160]


def ist_link(text: str) -> bool:
    text = text.strip()
    if not re.fullmatch(r"https?://\S{1,4000}", text, re.I):
        return False
    try:
        return bool(urlsplit(text).hostname)
    except ValueError:
        return False


def _hash(pfad: Path, frisch: bool = False) -> str:
    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        if frisch:                   # nicht aus dem Zwischenspeicher dieses Rechners, sondern neu von der Platte
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while stueck := f.read(1024 * 1024):
            h.update(stueck)
    return h.hexdigest()


def _stimmt(pfad: Path, soll: str) -> bool:
    """Zweimal lesen, bevor eine Datei als beschädigt gilt: Auch ein Lesefehler kann eine Abweichung vortäuschen."""
    return any(_hash(pfad, frisch=True) == soll for _ in range(2))


def _ordner_sichern(ordner: Path) -> None:
    fd = os.open(ordner, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Eingang:
    def __init__(self, db: Datenbank, daten: Path, max_datei: int, frei: int, frei_klein: int):
        self.db, self.wurzel, self.tmp = db, daten / "eingang", daten / "eingang" / "tmp"
        self.max_datei, self.frei, self.frei_klein = max_datei, frei, frei_klein
        self._sperre = threading.Lock()          # Ablegen, Löschen und Wiederherstellen laufen nacheinander
        self._offen = 0

    # ---------- Annehmen ----------
    def _platz(self, art: str, geschrieben: int, noch: int) -> None:
        klein = art != "datei" and geschrieben + noch <= KLEIN
        if shutil.disk_usage(self.tmp).free - noch < (self.frei_klein if klein else self.frei):
            raise EingangFehler(507, "Auf dem Server ist nicht genug Platz frei.")

    def _part_oeffnen(self) -> tuple[Path, int]:
        self.tmp.mkdir(parents=True, exist_ok=True, mode=0o700)
        pfad = self.tmp / f"{secrets.token_hex(16)}.part"
        return pfad, os.open(pfad, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    async def annehmen(self, inhalt, kennung: str, art: str, quelle: str = "", name: str = "", mime: str = "",
                       groesse: int | None = None, sha256: str = "", ziel: str = "", zeit: int = 0) -> dict:
        """inhalt: Datenstrom mit readany() (aiohttp). Liefert die Antwort für den Absender oder wirft EingangFehler."""
        if not UUID4.fullmatch(kennung) or art not in ARTEN or ziel not in ("", *ZIELE) or (sha256 and not SHA.fullmatch(sha256)) or (groesse is not None and groesse < 0):
            raise EingangFehler(400, "Ungültige Anfrage.")
        if (groesse or 0) > self.max_datei:
            raise EingangFehler(413, f"Homie nimmt höchstens {self.max_datei // 1024 ** 2} MB je Datei an.")
        if self._offen >= GLEICHZEITIG:
            raise EingangFehler(503, "Es laufen schon mehrere Übertragungen. Gleich noch einmal versuchen.")
        self._offen += 1
        part, fd = None, -1
        try:
            part, fd = await asyncio.to_thread(self._part_oeffnen)
            await asyncio.to_thread(self._platz, art, 0, groesse or 0)
            h, zahl, geprueft = hashlib.sha256(), 0, 0
            while True:
                try:
                    stueck = await asyncio.wait_for(inhalt.readany(), STILLSTAND)
                except asyncio.TimeoutError:
                    raise EingangFehler(408, "Die Übertragung ist stehen geblieben.") from None
                if not stueck:
                    break
                zahl += len(stueck)
                if zahl > self.max_datei:
                    raise EingangFehler(413, f"Homie nimmt höchstens {self.max_datei // 1024 ** 2} MB je Datei an.")
                if zahl - geprueft >= 8 * KLEIN:
                    geprueft = zahl
                    await asyncio.to_thread(self._platz, art, zahl, 0)
                await asyncio.to_thread(self._schreiben, fd, stueck, h)
            if zahl == 0:
                raise EingangFehler(400, "Es kam kein Inhalt an.")
            if (groesse is not None and zahl != groesse) or (sha256 and h.hexdigest() != sha256):
                raise EingangFehler(422, "Der Inhalt kam nicht vollständig oder verändert an.")
            zeile = {"id": kennung, "art": art, "dateiname": sauberer_name(name) if art == "datei" else sauberer_titel(name), "mime": mime.lower() if MIME.fullmatch(mime.lower()) else "",
                     "groesse": zahl, "sha256": h.hexdigest(), "quelle": quelle if quelle in QUELLEN else "",
                     "weiter": ziel, "zeit": zeit if 946_684_800 < zeit <= time.time() else 0}
            return await asyncio.to_thread(self._ablegen, part, fd, zeile)
        except OSError as e:
            if e.errno in (28, 122):             # Platte oder Kontingent voll
                raise EingangFehler(507, "Auf dem Server ist nicht genug Platz frei.") from e
            raise
        finally:
            self._offen -= 1
            if fd >= 0:
                os.close(fd)
            if part is not None:
                part.unlink(missing_ok=True)

    @staticmethod
    def _schreiben(fd: int, stueck: bytes, h) -> None:
        h.update(stueck)
        rest = memoryview(stueck)
        while rest:
            rest = rest[os.write(fd, rest):]

    @staticmethod
    def _beschreiben(part: Path, z: dict) -> None:
        """Titel und kurze Vorschau. Ein „Link“, der keiner ist, wird als Text geführt."""
        z["titel"], z["vorschau"] = z["dateiname"] or "Datei ohne Namen", ""
        if z["art"] == "datei":
            return
        with open(part, "rb") as f:
            text = f.read(64 * 1024).decode("utf-8", "replace")
        z["art"] = "link" if z["groesse"] <= 8192 and ist_link(text) else "text"
        sauber = "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs") else " " for c in text).strip()
        z["titel"] = z["dateiname"] or next((t.strip() for t in sauber.splitlines() if t.strip()), "Text")[:160]
        z["vorschau"] = sauber[:4000] if z["art"] == "link" else sauber[:400]
        z["dateiname"] = ""

    def _ablegen(self, part: Path, fd: int, z: dict) -> dict:
        os.fsync(fd)
        with self._sperre:
            alt = self.db.eine("SELECT * FROM eingang WHERE id=?", (z["id"],))
            if alt is not None:
                if alt["sha256"] != z["sha256"]:
                    raise EingangFehler(409, "Unter dieser Kennung liegt schon etwas anderes.")
                if alt["zustand"] in ("loeschen", "endgueltig"):
                    return {"ok": True, "id": z["id"], "geloescht": True}
                if alt["zustand"] == "gespeichert" and (self.wurzel / alt["pfad"]).is_file():
                    return {"ok": True, "id": z["id"]}
                # Datei fehlt oder ist beschädigt und kommt gerade heil noch einmal: den Platz neu belegen
                self.db.ausfuehren("UPDATE eingang SET zustand='uebertragung' WHERE id=?", (z["id"],))
                pfad = alt["pfad"]
                (self.wurzel / pfad).unlink(missing_ok=True)
            else:
                self._beschreiben(part, z)
                pfad = time.strftime("%Y/%m/", time.gmtime()) + z["id"]
                self.db.ausfuehren(
                    "INSERT INTO eingang (id, art, titel, vorschau, dateiname, mime, groesse, sha256, quelle, pfad, angelegt, zeit, weiter, weiter_stand, zustand) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'uebertragung')",
                    (z["id"], z["art"], z["titel"], z["vorschau"], z["dateiname"], z["mime"], z["groesse"], z["sha256"], z["quelle"], pfad, int(time.time()),
                     z["zeit"], z["weiter"], "wartet" if z["weiter"] else ""))
            ziel = self.wurzel / pfad
            try:
                ziel.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                os.link(part, ziel)              # schlägt fehl, statt etwas zu überschreiben
                part.unlink()
                for ordner in (ziel.parent, ziel.parent.parent, self.wurzel, self.wurzel.parent):
                    _ordner_sichern(ordner)
                if not _stimmt(ziel, z["sha256"]):
                    ziel.unlink()
                    raise EingangFehler(500, "Der Server hat die Datei nicht fehlerfrei gespeichert. Bitte noch einmal senden.")
            except BaseException:
                if not ziel.exists():
                    if alt is None:
                        self.db.ausfuehren("DELETE FROM eingang WHERE id=?", (z["id"],))
                    else:
                        self.db.ausfuehren("UPDATE eingang SET zustand='fehler', fehler=? WHERE id=?", (FEHLT, z["id"]))
                raise
            self.db.ausfuehren("UPDATE eingang SET zustand='gespeichert', fehler='', geprueft=? WHERE id=?", (int(time.time()), z["id"]))
            return {"ok": True, "id": z["id"]}

    # ---------- Zeigen ----------
    def liste(self, papierkorb: bool = False, vor: int = 0, anzahl: int = 50) -> dict:
        zeilen = self.db.alle(
            "SELECT e.rowid AS nr, e.*, (SELECT MIN(d.angelegt) FROM eingang d WHERE d.sha256=e.sha256 AND d.rowid<e.rowid AND d.zustand='gespeichert') AS schon_am "
            f"FROM eingang e WHERE e.zustand IN ('gespeichert','fehler') AND e.geloescht {'>' if papierkorb else '='} 0 AND (?=0 OR e.rowid<?) "
            "ORDER BY e.rowid DESC LIMIT ?", (vor, vor, anzahl + 1))
        felder = ("nr", "id", "art", "titel", "vorschau", "mime", "groesse", "quelle", "angelegt", "zustand", "fehler", "geloescht", "schon_am", "weiter", "weiter_stand", "weiter_text")
        return {"eintraege": [{f: z[f] for f in felder} for z in zeilen[:anzahl]], "weitere": len(zeilen) > anzahl,
                "papierkorb": self.db.eine("SELECT COUNT(*) AS n FROM eingang WHERE zustand IN ('gespeichert','fehler') AND geloescht>0")["n"],
                "grenzen": {"datei": self.max_datei}}

    def original(self, kennung: str) -> tuple[Path, str] | None:
        """Datei und Name zum Herunterladen – auch aus dem Papierkorb und auch, wenn sie als beschädigt gilt."""
        z = self.db.eine("SELECT * FROM eingang WHERE id=? AND zustand IN ('gespeichert','fehler')", (kennung,)) if UUID4.fullmatch(kennung) else None
        if z is None or not (self.wurzel / z["pfad"]).is_file():
            return None
        return self.wurzel / z["pfad"], z["dateiname"] or (f"{sauberer_name(z['titel'])[:60] or 'Text'}.txt" if z["art"] != "datei" else "Datei")

    # ---------- Weitergeben ----------
    def weiter_anfordern(self, kennung: str, ziel: str, trotzdem: bool = False) -> None:
        """Auf Wunsch des Nutzers übergeben. War schon eine Übergabe unterwegs und ihr Ausgang unklar, nur mit trotzdem."""
        if ziel not in ZIELE:
            raise EingangFehler(400, "Ungültige Anfrage.")
        with self._sperre:
            z = self.db.eine("SELECT * FROM eingang WHERE id=? AND zustand='gespeichert' AND geloescht=0", (kennung,))
            if z is None:
                raise EingangFehler(404, "Das gibt es hier nicht mehr.")
            if z["weiter_stand"] in ("wartet", "laeuft"):
                raise EingangFehler(409, "Die Übergabe läuft gerade.")
            if z["weiter_stand"] == "fertig":
                raise EingangFehler(409, "Das hat der Assistent schon bekommen.")
            if z["weiter_stand"] == "unklar" and not trotzdem:
                raise EingangFehler(409, "Es ist unklar, ob der Assistent das schon bekommen hat.")
            self.db.ausfuehren("UPDATE eingang SET weiter=?, weiter_stand='wartet', weiter_text='' WHERE id=?", (ziel, kennung))

    def weiter_nehmen(self, kennung: str) -> dict | None:
        """Nimmt einen wartenden Auftrag – genau einmal, auch wenn mehrere zugleich fragen."""
        with self._sperre:
            if self.db.ausfuehren("UPDATE eingang SET weiter_stand='laeuft' WHERE id=? AND weiter_stand='wartet' AND zustand='gespeichert'", (kennung,)).rowcount != 1:
                return None
            z = self.db.eine("SELECT * FROM eingang WHERE id=?", (kennung,))
            # Der Assistent benennt nach der Sekunde: Zwei Belege mit derselben Zeit überschrieben sich dort gegenseitig.
            t = z["weiter_zeit"] or z["zeit"] or z["angelegt"]
            while self.db.eine("SELECT 1 FROM eingang WHERE weiter_zeit=? AND id!=?", (t, kennung)):
                t += 1
            self.db.ausfuehren("UPDATE eingang SET weiter_zeit=? WHERE id=?", (t, kennung))
            return {**dict(z), "weiter_zeit": t}

    def weiter_inhalt(self, z: dict, hoechstens: int, notiz_hoechstens: int) -> tuple[bytes, str]:
        """Inhalt und Art für den Assistenten. Wirft EingangFehler, wenn sich das Element dafür nicht eignet."""
        if z["weiter"] == "notiz" and (z["art"] == "datei" or z["groesse"] > notiz_hoechstens):
            raise EingangFehler(422, "Eine Notiz muss Text sein und darf höchstens etwa 20.000 Zeichen haben.")
        if z["groesse"] > hoechstens:
            raise EingangFehler(422, "Für den Assistenten ist die Datei zu groß.")
        try:
            inhalt = (self.wurzel / z["pfad"]).read_bytes()
        except OSError:
            raise EingangFehler(422, FEHLT) from None
        if hashlib.sha256(inhalt).hexdigest() != z["sha256"]:
            raise EingangFehler(422, VERAENDERT)
        if z["weiter"] == "notiz":
            try:
                text = inhalt.decode("utf-8").strip()
            except UnicodeDecodeError:
                text = ""
            if len(text.encode()) < 3:
                raise EingangFehler(422, "Die Notiz ist leer.")
            return text.encode(), "text/plain; charset=utf-8"
        for anfang, art in ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png")):
            if inhalt.startswith(anfang):
                return inhalt, art
        if inhalt[:4] == b"RIFF" and inhalt[8:12] == b"WEBP":
            return inhalt, "image/webp"
        raise EingangFehler(422, "Der Assistent liest nur Fotos (JPEG, PNG oder WebP).")

    def weiter_ende(self, kennung: str, stand: str, text: str = "") -> None:
        """War eine frühere Übergabe unklar, klärt ein neuer Fehlschlag das nicht: Es bleibt bei „unklar“, bis eine sicher ankommt."""
        with self._sperre:
            self.db.ausfuehren("UPDATE eingang SET weiter_stand=CASE WHEN ?='gescheitert' AND weiter_offen=1 THEN 'unklar' ELSE ? END, weiter_text=?, "
                               "weiter_offen=CASE ? WHEN 'fertig' THEN 0 WHEN 'unklar' THEN 1 ELSE weiter_offen END WHERE id=? AND weiter_stand='laeuft'",
                               (stand, stand, text[:300], stand, kennung))

    def weiter_wartend(self) -> list[str]:
        return [z["id"] for z in self.db.alle("SELECT id FROM eingang WHERE weiter_stand='wartet' AND zustand='gespeichert' ORDER BY rowid")]

    # ---------- Löschen ----------
    def papierkorb(self, kennung: str, hinein: bool) -> bool:
        with self._sperre:
            return self.db.ausfuehren("UPDATE eingang SET geloescht=? WHERE id=? AND zustand IN ('gespeichert','fehler')",
                                      (int(time.time()) if hinein else 0, kennung)).rowcount == 1

    def endgueltig(self, kennung: str) -> bool:
        """Nur aus dem Papierkorb. Es bleiben Kennung, Prüfsumme und Zeit, damit ein spätes erneutes Senden nichts zurückbringt,
        und weiter_zeit, damit der Assistent unter dieser Sekunde nie einen anderen Beleg bekommt."""
        with self._sperre:
            if self.db.ausfuehren("UPDATE eingang SET zustand='loeschen' WHERE id=? AND geloescht>0 AND zustand IN ('gespeichert','fehler')", (kennung,)).rowcount != 1:
                return False
            self._fertig_loeschen(self.db.eine("SELECT * FROM eingang WHERE id=?", (kennung,)))
            return True

    def _fertig_loeschen(self, z) -> None:
        ziel = self.wurzel / z["pfad"]
        ziel.unlink(missing_ok=True)
        if ziel.parent.is_dir():
            _ordner_sichern(ziel.parent)
        self.db.ausfuehren("UPDATE eingang SET zustand='endgueltig', art='', titel='', vorschau='', dateiname='', mime='', groesse=0, quelle='', pfad='', fehler='', zeit=0, weiter='', weiter_stand='', weiter_text='', weiter_offen=0 WHERE id=?", (z["id"],))

    # ---------- Aufräumen und Nachprüfen ----------
    def aufraeumen(self) -> None:
        """Beim Start: halbe Übertragungen beenden oder verwerfen, fehlende und namenlose Dateien sichtbar machen."""
        with self._sperre:
            self.tmp.mkdir(parents=True, exist_ok=True, mode=0o700)
            for rest in self.tmp.glob("*.part"):
                rest.unlink(missing_ok=True)
            for z in self.db.alle("SELECT * FROM eingang WHERE zustand!='endgueltig'"):
                ziel = self.wurzel / z["pfad"]
                da = ziel.is_file()
                try:
                    if z["zustand"] == "loeschen":
                        self._fertig_loeschen(z)
                    elif z["zustand"] == "uebertragung" and not da:
                        self.db.ausfuehren("DELETE FROM eingang WHERE id=?", (z["id"],))
                    elif z["zustand"] == "uebertragung":
                        self._stand(z["id"], "" if _stimmt(ziel, z["sha256"]) else VERAENDERT)
                    elif not da and z["fehler"] != FEHLT:
                        self._stand(z["id"], FEHLT)
                    elif da and z["fehler"] == FEHLT:
                        self._stand(z["id"], "" if _stimmt(ziel, z["sha256"]) else VERAENDERT)
                except OSError as e:             # eine unlesbare Datei darf nicht das ganze Homie aufhalten
                    print(f"Eingang: Datei beim Aufräumen nicht lesbar ({type(e).__name__})", flush=True)
                    self._stand(z["id"], UNLESBAR)
            self.db.ausfuehren("UPDATE eingang SET weiter_stand='unklar', weiter_offen=1, weiter_text='Homie wurde während der Übergabe beendet.' WHERE weiter_stand='laeuft'")
            for datei in self.wurzel.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/*"):
                if datei.is_symlink() or not datei.is_file() or not UUID4.fullmatch(datei.name) or self.db.eine("SELECT 1 FROM eingang WHERE id=?", (datei.name,)):
                    continue
                try:
                    s, summe = datei.stat(), _hash(datei)
                except OSError as e:
                    print(f"Eingang: Datei ohne Eintrag nicht lesbar ({type(e).__name__})", flush=True)
                    continue
                self.db.ausfuehren("INSERT INTO eingang (id, art, titel, quelle, groesse, sha256, pfad, angelegt, zustand, geprueft) VALUES (?,'datei','Ohne Angaben','gefunden',?,?,?,?,'gespeichert',?)",
                                   (datei.name, s.st_size, summe, str(datei.relative_to(self.wurzel)), int(s.st_mtime), int(time.time())))

    def _stand(self, kennung: str, fehler: str) -> None:
        self.db.ausfuehren("UPDATE eingang SET zustand=?, fehler=?, geprueft=? WHERE id=? AND zustand IN ('uebertragung','gespeichert','fehler')",
                           ("fehler" if fehler else "gespeichert", fehler, int(time.time()), kennung))

    def nachpruefen(self, aelter: int = 7 * 86400, anzahl: int = 20) -> int:
        """Vergleicht die am längsten nicht geprüften Dateien mit ihrer Prüfsumme. Meldet nur, ändert und löscht keine Datei."""
        zeilen = self.db.alle("SELECT * FROM eingang WHERE zustand IN ('gespeichert','fehler') AND geprueft<? ORDER BY geprueft LIMIT ?", (int(time.time()) - aelter, anzahl))
        for z in zeilen:
            try:
                fehler = "" if _stimmt(self.wurzel / z["pfad"], z["sha256"]) else VERAENDERT
            except FileNotFoundError:
                fehler = FEHLT
            except OSError:
                fehler = UNLESBAR
            with self._sperre:
                self._stand(z["id"], fehler)
        return len(zeilen)


# ---------- Sichern und Zurückspielen (python -m homie eingang-sichern / eingang-zurueckspielen) ----------
SPALTEN = ("id", "art", "titel", "vorschau", "dateiname", "mime", "groesse", "sha256", "quelle", "pfad", "angelegt", "zustand", "geloescht", "zeit",
           "weiter", "weiter_stand", "weiter_text", "weiter_zeit", "weiter_offen")


class _Aufgefuellt:
    """Liest eine Datei in genau der angekündigten Länge. Bricht das Lesen ab, folgen Nullen: Das tar bleibt gültig, und der
    Empfänger verwirft diese eine Datei wegen ihrer Prüfsumme, statt dass alle folgenden fehlen."""
    def __init__(self, datei):
        self.datei, self.kaputt = datei, False

    def read(self, n: int) -> bytes:
        try:
            stueck = b"" if self.kaputt else self.datei.read(n)
        except OSError:
            stueck = b""
        if len(stueck) < n:
            self.kaputt = True
        return stueck + bytes(n - len(stueck))


def sichern(db: Datenbank, wurzel: Path, schon_da: set[str], aus) -> tuple[int, list[str]]:
    """Schreibt ein tar: zuerst eingang.json mit allen Angaben, dann die Originale, die der Empfänger noch nicht hat.
    Beschädigte Dateien bleiben draußen, damit sie nie eine heile Kopie ersetzen. Schlüssel und Konto sind nicht dabei.
    Ergebnis: Zahl der übertragenen Dateien und Kennungen, die sich nicht lesen ließen."""
    zeilen = [{s: z[s] for s in SPALTEN} for z in db.alle("SELECT * FROM eingang ORDER BY rowid")]
    zahl, unlesbar = 0, []
    with tarfile.open(fileobj=aus, mode="w|") as tar:
        liste = json.dumps(zeilen, ensure_ascii=False).encode()
        kopf = tarfile.TarInfo("eingang.json")
        kopf.size = len(liste)
        tar.addfile(kopf, io.BytesIO(liste))
        for z in zeilen:
            if z["zustand"] != "gespeichert" or z["id"] in schon_da:
                continue
            try:
                datei = open(wurzel / z["pfad"], "rb")
            except FileNotFoundError:            # gerade endgültig gelöscht, oder sie fehlt: der Empfänger merkt es an der Liste
                continue
            except OSError:
                unlesbar.append(z["id"])
                continue
            with datei:
                kopf = tarfile.TarInfo(z["pfad"])
                kopf.size = z["groesse"]
                inhalt = _Aufgefuellt(datei)
                tar.addfile(kopf, inhalt)
                if inhalt.kaputt:
                    unlesbar.append(z["id"])
                else:
                    zahl += 1
    return zahl, unlesbar


def zurueckspielen(db: Datenbank, ein: "Eingang", quelle) -> tuple[int, int, int]:
    """Nimmt so ein tar wieder auf: ergänzt Fehlendes, ersetzt beschädigte Dateien und füllt Einträge „Ohne Angaben“ wieder aus.
    Heiles und endgültig Gelöschtes bleibt unangetastet. Ergebnis: neu, repariert, nicht übernommen."""
    ein.tmp.mkdir(parents=True, exist_ok=True, mode=0o700)
    neu = repariert = nicht = 0
    offen: dict[str, tuple[dict, str, str]] = {}      # Name im tar → Angaben, Platz hier, was zu tun ist

    def eintragen(z: dict, pfad: str, was: str) -> None:
        w = {**{s: z[s] for s in SPALTEN}, "pfad": pfad, "zustand": "gespeichert"}
        if was == "neu":
            db.ausfuehren(f"INSERT INTO eingang ({', '.join(SPALTEN)}, geprueft) VALUES ({', '.join('?' * len(SPALTEN))}, ?)", (*(w[s] for s in SPALTEN), int(time.time())))
        elif was == "angaben":
            db.ausfuehren(f"UPDATE eingang SET {', '.join(s + '=?' for s in SPALTEN[1:])}, fehler='', geprueft=? WHERE id=?", (*(w[s] for s in SPALTEN[1:]), int(time.time()), z["id"]))
        else:
            db.ausfuehren("UPDATE eingang SET zustand='gespeichert', fehler='', geprueft=? WHERE id=? AND zustand IN ('gespeichert','fehler')", (int(time.time()), z["id"]))

    def heil(pfad: Path, soll: str) -> bool:
        try:
            return _stimmt(pfad, soll)
        except OSError:
            return False

    with tarfile.open(fileobj=quelle, mode="r|") as tar:
        for teil in tar:
            if teil.name == "eingang.json":
                for z in json.load(tar.extractfile(teil)):
                    da = db.eine("SELECT * FROM eingang WHERE id=?", (z["id"],))
                    if not UUID4.fullmatch(z["id"]) or z["zustand"] not in ("gespeichert", "fehler", "endgueltig") or (da and da["zustand"] in ("loeschen", "endgueltig", "uebertragung")):
                        continue
                    if z["zustand"] == "endgueltig":
                        if da is None:
                            db.ausfuehren(f"INSERT INTO eingang ({', '.join(SPALTEN)}) VALUES ({', '.join('?' * len(SPALTEN))})", tuple(z[s] for s in SPALTEN))
                        continue
                    if not re.fullmatch(r"[0-9]{4}/[0-9]{2}/" + z["id"], z["pfad"]):
                        nicht += 1
                        continue
                    if z["weiter_stand"] in ("wartet", "laeuft"):       # ob das je ankam, weiß nach dem Zurückspielen niemand
                        z["weiter_stand"], z["weiter_offen"], z["weiter_text"] = "unklar", 1, "Aus einer Sicherung zurückgespielt."
                    if da is None:
                        offen[z["pfad"]] = (z, z["pfad"], "neu")
                    elif da["quelle"] == "gefunden" and z["quelle"] != "gefunden":
                        if heil(ein.wurzel / da["pfad"], z["sha256"]):
                            eintragen(z, da["pfad"], "angaben")
                            repariert += 1
                        else:
                            offen[z["pfad"]] = (z, da["pfad"], "angaben")
                    elif da["sha256"] != z["sha256"]:
                        nicht += 1                      # hier liegt unter dieser Kennung etwas anderes: nicht überschreiben
                    elif not heil(ein.wurzel / da["pfad"], z["sha256"]):
                        offen[z["pfad"]] = (z, da["pfad"], "datei")
                    elif da["zustand"] == "fehler":
                        eintragen(z, da["pfad"], "datei")
                        repariert += 1
                continue
            z, pfad, was = offen.get(teil.name, (None, "", ""))
            if z is None or not teil.isfile():
                continue
            part, fd = ein._part_oeffnen()
            try:
                inhalt = tar.extractfile(teil)
                while stueck := inhalt.read(1024 * 1024):
                    ein._schreiben(fd, stueck, hashlib.sha256())
                os.fsync(fd)
                if not _stimmt(part, z["sha256"]):
                    continue
                ziel = ein.wurzel / pfad
                ziel.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                os.replace(part, ziel)                  # an dieser Stelle liegt nichts oder eine nachweislich beschädigte Datei
                for ordner in (ziel.parent, ziel.parent.parent, ein.wurzel):
                    _ordner_sichern(ordner)
                eintragen(z, pfad, was)
                del offen[teil.name]
                neu, repariert = neu + (was == "neu"), repariert + (was != "neu")
            finally:
                os.close(fd)
                part.unlink(missing_ok=True)
    return neu, repariert, nicht + len(offen)


def download_kopf(name: str) -> dict[str, str]:
    """Immer herunterladen, nie im Browser ausführen – auch HTML und SVG nicht."""
    return {"Content-Type": "application/octet-stream", "Content-Disposition": f"attachment; filename=\"download\"; filename*=UTF-8''{quote(name, safe='')}",
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'", "Cache-Control": "private, no-store"}


def name_lesen(roh: str) -> str:
    return unquote(roh[:2000], errors="replace")
