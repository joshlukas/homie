"""Modul-Register.

Jedes Modul erklärt hier, welchen Dienst und welche Schlüssel es braucht. Es erscheint erst im Menü,
wenn das erfüllt ist: ein passender Dienst ist verbunden und seine Schlüssel liegen in der Ablage.
Ein neues Modul = ein Eintrag in MODULE und seine Seite in server.modulseite.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .ablage import Ablage
from .db import Datenbank


@dataclass(frozen=True)
class Bedarf:
    art: str                       # Art des Dienstes, "*" = irgendein Dienst
    bezeichnung: str               # für Menschen: was ist das, mit Beispiel
    schluessel: tuple[str, ...] = ()   # Namen der nötigen Schlüssel, z. B. ("token",)
    zustand: str = "verbunden"     # "verbunden" (Standard) oder "gefunden"


@dataclass(frozen=True)
class Modul:
    id: str
    titel: str
    beschreibung: str
    braucht: tuple[Bedarf, ...] = ()
    kern: bool = False             # Kern-Module sind immer da (Eingang, Blueprint, Onboarding)
    farbe: str = "#8e4ec6"
    menue: bool = True             # False: kein eigener Menüpunkt – die Seite gehört zu einem anderen (siehe ziel)
    ziel: str = ""                 # abweichende Adresse der Seite
    platz: str = "mehr"            # wo im Menü: "haupt" (immer sichtbar), "mehr" (aufklappbar) oder "plus" (steckt im Plus-Knopf)

    @property
    def pfad(self) -> str:
        return self.ziel or (f"/{self.id}" if self.kern else f"/m/{self.id}")


@dataclass
class ModulStand:
    modul: Modul
    aktiv: bool
    fehlt: list[str] = field(default_factory=list)   # verständliche Sätze, was noch fehlt

    def als_dict(self) -> dict:
        m = self.modul
        return {
            "id": m.id, "titel": m.titel, "beschreibung": m.beschreibung, "kern": m.kern, "aktiv": self.aktiv,
            "braucht": [{"art": b.art, "bezeichnung": b.bezeichnung, "schluessel": list(b.schluessel)} for b in m.braucht],
            "fehlt": self.fehlt,
        }


MODULE: tuple[Modul, ...] = (
    Modul(
        "tag", "Heute", "Was noch frei ist, was ansteht und was auf ein Ja oder Nein wartet.",
        (Bedarf("homeassistant", "Home Assistant (kennt Kalender und Gesundheitswerte vom Handy)", ("token",)),), farbe="#ffc53d", platz="haupt",
    ),
    Modul(
        "aufnahme", "Aufnahme", "Sprachnotizen aufnehmen; eine lokale KI schreibt mit und ordnet ein.",
        (Bedarf("assistent", "ein Notiz-Assistent (eigener Dienst, der Sprachnotizen verschriftlicht)", ("token",)),), farbe="#8e4ec6", platz="plus",
    ),
    Modul(
        "gedaechtnis", "Gedächtnis", "Fragen an die eigenen Notizen, Dokumente und das Profil stellen.",
        (Bedarf("assistent", "ein Notiz-Assistent (eigener Dienst, mit Gedächtnis)", ("token",)),), farbe="#8e4ec6",
    ),
    Modul(
        "einkauf", "Einkaufsliste", "Was noch gebraucht wird – im Laden abhaken, auch ohne Empfang.",
        (Bedarf("homeassistant", "Home Assistant (führt die Liste)", ("token",)),), farbe="#f76b15",
    ),
    Modul(
        "gesundheit", "Gesundheit", "Schlaf, Bewegung und Messwerte im Verlauf.",
        (Bedarf("homeassistant", "Home Assistant (mit der Handy-App, die Gesundheitswerte meldet)", ("token",)),), farbe="#e5484d",
    ),
    Modul(
        "finanzen", "Geld", "Kontostand, Ausgaben und Ausblick auf den Monat.",
        (Bedarf("assistent", "ein Notiz-Assistent (eigener Dienst, der Kontoumsätze auswertet)", ("token",)),), farbe="#30a46c", platz="haupt",
    ),
    Modul(
        "dokumente", "Dokumente", "Post und Unterlagen durchsuchen und lesen.",
        (Bedarf("dokumente", "ein Dokumentenarchiv (z. B. Paperless-ngx)", ("token",)),), farbe="#0090ff", platz="haupt",
    ),
    Modul(
        "netzplan", "Netzplan", "Alle Geräte und Dienste im Heimnetz als Plan.",
        (Bedarf("*", "mindestens ein gefundenes Gerät (nach der ersten Erkundung)", zustand="gefunden"),), farbe="#0090ff",
        menue=False, ziel="/blueprint/netz",
    ),
    Modul(
        "assistent", "Assistent", "Was der Notiz-Assistent über dich gelernt hat und was die KI kostet.",
        (Bedarf("assistent", "ein Notiz-Assistent (eigener Dienst)", ("token",)),), farbe="#a36bff",
        menue=False, ziel="/blueprint/assistent",
    ),
    Modul("eingang", "Eingang", "Texte, Links und Dateien ablegen; die Originale bleiben unverändert erhalten.", kern=True, farbe="#f76b15", platz="plus"),
    Modul("blueprint", "Blueprint", "Dein Heimnetz an einem Ort: eigener Plan, Zustand der Dienste, Netzplan und Assistent.", kern=True),
    Modul("onboarding", "Onboarding", "Dienste finden, verbinden und Module freischalten.", kern=True),
)


def schluesselname(dienst_id: int, schluessel: str) -> str:
    return f"dienst:{dienst_id}:{schluessel}"


def stand(db: Datenbank, ablage: Ablage) -> list[ModulStand]:
    dienste = db.alle("SELECT id, art, zustand FROM dienst WHERE zustand != 'ignoriert'")
    geraete = db.eine("SELECT COUNT(*) AS n FROM geraet")["n"]
    ergebnis = []
    for m in MODULE:
        fehlt: list[str] = []
        for b in m.braucht:
            passend = [d for d in dienste if b.art in ("*", d["art"])]
            if b.zustand == "verbunden":
                verbunden = [d for d in passend if d["zustand"] == "verbunden"]
                if not passend:
                    fehlt.append(f"Noch nicht gefunden: {b.bezeichnung}.")
                elif not verbunden:
                    fehlt.append(f"Gefunden, aber noch nicht verbunden: {b.bezeichnung}.")
                elif not any(all(ablage.lesbar(schluesselname(d["id"], s)) for s in b.schluessel) for d in verbunden):
                    if any(all(ablage.hat(schluesselname(d["id"], s)) for s in b.schluessel) for d in verbunden):
                        fehlt.append(f"Schlüssel lässt sich nicht öffnen, bitte trennen und neu verbinden: {b.bezeichnung}.")
                    else:
                        fehlt.append(f"Schlüssel fehlt für: {b.bezeichnung}.")
            elif not passend and not (b.art == "*" and geraete):
                fehlt.append(f"Noch nicht vorhanden: {b.bezeichnung}.")
        ergebnis.append(ModulStand(m, aktiv=m.kern or not fehlt, fehlt=fehlt))
    return ergebnis
