"""SQLite-Datenbank im Datenordner. Enthält Konto, Sitzungen, gefundene Dienste und die verschlüsselte Ablage."""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS konto (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    passwort TEXT NOT NULL,
    angelegt INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sitzung (
    kennung TEXT PRIMARY KEY,          -- SHA-256 des Cookie-Werts, nie der Wert selbst
    csrf TEXT NOT NULL,
    angelegt INTEGER NOT NULL,
    zuletzt INTEGER NOT NULL,
    ablauf INTEGER NOT NULL,
    geraet TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS dienst (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    art TEXT NOT NULL,                 -- z. B. homeassistant, dokumente, ki-lokal
    name TEXT NOT NULL,
    adresse TEXT NOT NULL DEFAULT '',
    zustand TEXT NOT NULL DEFAULT 'gefunden',  -- gefunden | verbunden | ignoriert
    gefunden INTEGER NOT NULL,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS geraet (             -- Ergebnis der letzten Erkundung: Geräte im Heimnetz
    ip TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    mac TEXT NOT NULL DEFAULT '',
    ports TEXT NOT NULL DEFAULT '[]',
    sonstiges TEXT NOT NULL DEFAULT '[]',       -- unbekannte Webseiten und einfache Dienste auf dem Gerät
    gesehen INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS container (          -- Docker-Container auf diesem Rechner (nur gelesen)
    name TEXT PRIMARY KEY,
    image TEXT NOT NULL DEFAULT '',
    zustand TEXT NOT NULL DEFAULT '',
    ports TEXT NOT NULL DEFAULT '[]',
    stack TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS merk (
    name TEXT PRIMARY KEY,
    wert TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plan (               -- Pläne: erst lesen und bestätigen, dann ausführen
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rezept TEXT NOT NULL,
    titel TEXT NOT NULL,
    parameter TEXT NOT NULL,
    inhalt TEXT NOT NULL,                       -- Schritte, Prüfung, Grenzen, technische Angaben
    zustand TEXT NOT NULL DEFAULT 'entwurf',    -- entwurf | verworfen | bestaetigt | laeuft | fertig | fehler
    von TEXT NOT NULL DEFAULT '',
    angelegt INTEGER NOT NULL,
    geaendert INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS agent (              -- Schlüssel für helfende Agenten, nur als SHA-256
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kennung TEXT NOT NULL UNIQUE,
    angelegt INTEGER NOT NULL,
    zuletzt INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS eingang (            -- abgelegte Texte, Links und Dateien; die Originale liegen im Ordner „eingang“
    id TEXT PRIMARY KEY,                        -- UUID vom Absender: erneutes Senden legt nichts doppelt an
    art TEXT NOT NULL,                          -- text | link | datei
    titel TEXT NOT NULL DEFAULT '',
    vorschau TEXT NOT NULL DEFAULT '',
    dateiname TEXT NOT NULL DEFAULT '',
    mime TEXT NOT NULL DEFAULT '',              -- Angabe des Absenders, nur zur Anzeige
    groesse INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL,
    quelle TEXT NOT NULL DEFAULT '',
    pfad TEXT NOT NULL DEFAULT '',              -- unterhalb von „eingang“
    angelegt INTEGER NOT NULL,
    zustand TEXT NOT NULL,                      -- siehe eingang.py
    fehler TEXT NOT NULL DEFAULT '',
    geloescht INTEGER NOT NULL DEFAULT 0,       -- im Papierkorb seit
    geprueft INTEGER NOT NULL DEFAULT 0,        -- Prüfsumme zuletzt verglichen
    zeit INTEGER NOT NULL DEFAULT 0,            -- Entstehung laut Absender (z. B. Aufnahmezeit eines Fotos)
    weiter TEXT NOT NULL DEFAULT '',            -- '' = nur abgelegt | notiz | beleg: Kopie an den Notiz-Assistenten
    weiter_stand TEXT NOT NULL DEFAULT '',      -- wartet | laeuft | fertig | gescheitert | unklar
    weiter_text TEXT NOT NULL DEFAULT '',
    weiter_zeit INTEGER NOT NULL DEFAULT 0,
    weiter_offen INTEGER NOT NULL DEFAULT 0     -- 1: Bei einer früheren Übergabe blieb unklar, ob sie ankam
);
CREATE INDEX IF NOT EXISTS eingang_sha ON eingang(sha256);
CREATE TABLE IF NOT EXISTS aufgabe (            -- neue Aufgaben auf dem Weg in die Liste von Home Assistant (siehe aufgaben.py)
    id TEXT PRIMARY KEY,                        -- Kennung der Lieferung und laufende Nummer
    kennung TEXT NOT NULL,                      -- dieselbe Lieferung noch einmal legt nichts doppelt an
    aufnahme TEXT NOT NULL DEFAULT '',          -- Name der Aufnahme beim Notiz-Assistenten; leer = in Homie angelegt
    pruefwert TEXT NOT NULL,                    -- Text und Fälligkeit als SHA-256: bleibt, wenn der Text nach der Übertragung entfernt ist
    text TEXT NOT NULL,                         -- nur bis zur Übertragung, danach leer
    faellig TEXT NOT NULL DEFAULT '',
    notiz TEXT NOT NULL,                        -- Beschreibung in Home Assistant, mit der Marke zum Wiedererkennen
    versucht INTEGER NOT NULL DEFAULT 0,        -- zuletzt abgeschickt, Ausgang noch offen
    uebertragen INTEGER NOT NULL DEFAULT 0,
    fehler TEXT NOT NULL DEFAULT '',
    angelegt INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS aufgabe_kennung ON aufgabe(kennung);
CREATE TABLE IF NOT EXISTS einkauf_schritt (    -- schon ausgeführte Schritte der Einkaufsliste, damit eine Wiederholung nichts überschreibt (siehe einkauf.py)
    nr TEXT PRIMARY KEY,
    stand TEXT NOT NULL,
    zeit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ablage (
    name TEXT PRIMARY KEY,             -- z. B. dienst:3:token
    nonce BLOB NOT NULL,
    geheim BLOB NOT NULL,              -- AES-256-GCM, nie Klartext
    geaendert INTEGER NOT NULL
);
"""


class Datenbank:
    """Eine Verbindung, durch eine Sperre geschützt. Für ein Dashboard im Heimnetz reicht das."""

    def __init__(self, pfad: Path):
        pfad.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(pfad.parent, 0o700)
        except OSError:
            pass
        self._sperre = threading.RLock()
        self._c = sqlite3.connect(pfad, check_same_thread=False, isolation_level=None)
        self._c.row_factory = sqlite3.Row
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.execute("PRAGMA synchronous=FULL")      # was als gespeichert gemeldet wird, übersteht auch einen Stromausfall
        self._c.execute("PRAGMA foreign_keys=ON")
        self._c.executescript(SCHEMA)
        # Spalten, die später dazukamen – bestehende Installationen bekommen sie nachgereicht.
        vorhanden = {z["name"] for z in self._c.execute("PRAGMA table_info(plan)")}
        for spalte in ("protokoll", "ergebnis"):
            if spalte not in vorhanden:
                self._c.execute(f"ALTER TABLE plan ADD COLUMN {spalte} TEXT NOT NULL DEFAULT ''")
        try:
            os.chmod(pfad, 0o600)
        except OSError:
            pass

    def ausfuehren(self, sql: str, werte: tuple = ()) -> sqlite3.Cursor:
        with self._sperre:
            return self._c.execute(sql, werte)

    def eine(self, sql: str, werte: tuple = ()) -> sqlite3.Row | None:
        with self._sperre:
            return self._c.execute(sql, werte).fetchone()

    def alle(self, sql: str, werte: tuple = ()) -> list[sqlite3.Row]:
        with self._sperre:
            return self._c.execute(sql, werte).fetchall()

    def schliessen(self) -> None:
        with self._sperre:
            self._c.close()
