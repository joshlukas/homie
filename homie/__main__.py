"""Start: `python -m homie`.

Weitere Befehle (im Container: `docker exec -i homie python -m homie …`):
  passwort-zuruecksetzen             Konto entfernen; im Browser legst du ein neues Passwort an.
  einstellung ich NAME               Dein Name, so wie er bei den geteilten Ausgaben steht (für „du schuldest / du bekommst“).
  plan-schluessel NR                 Gibt den privaten SSH-Schlüssel aus, den Homie für die VM aus Plan NR erzeugt hat (Benutzer „homie“).
  verbinden NAME FELD [FELD …]       Einen Dienst ohne Browser verbinden. Die Werte der Felder werden zeilenweise
        [--adresse URL]              von der Eingabe gelesen – nie als Argument, damit sie in keiner Befehlsliste stehen.
  eingang-sichern                    Schreibt den Eingang als tar auf die Ausgabe (ohne Schlüssel und Konto). Kennungen, die der
                                     Empfänger schon hat, stehen zeilenweise auf der Eingabe (siehe scripts/eingang-sicherung.py).
  eingang-zurueckspielen             Liest so ein tar von der Eingabe: ergänzt Fehlendes, repariert Beschädigtes, lässt Heiles in Ruhe.
  yamtrack-helfer                    Der kleine Helfer, der Gesehenes in Yamtrack einträgt (eigener Dienst in der Stackdatei).
"""
from __future__ import annotations

import asyncio
import json
import re
import sys

from aiohttp import web

from . import katalog, module, verbinden
from .ablage import Ablage, AblageFehler
from .anmeldung import Anmeldung
from .config import VERSION, laden
from .db import Datenbank
from .erkundung import von_hand
from .server import app_bauen


async def dienst_verbinden(db: Datenbank, ablage: Ablage, name: str, felder: list[str], werte: list[str], adresse: str = "") -> tuple[bool, str]:
    """Prüft die Schlüssel beim Dienst und legt sie verschlüsselt ab. Gibt nie einen Schlüssel aus."""
    if adresse:
        hinzu, meldung = await von_hand(db, adresse)
        if not hinzu and "schon eingetragen" not in meldung:
            return False, meldung
    treffer = [z for z in db.alle("SELECT id, name, adresse, details FROM dienst WHERE zustand != 'ignoriert'")
               if z["name"].lower() == name.lower() and (not adresse or z["adresse"].rstrip("/") == adresse.rstrip("/") or "://" not in adresse)]
    if len(treffer) != 1:
        return False, f"Unter dem Namen „{name}“ gibt es {len(treffer)} Dienste – erwartet wird genau einer."
    d = treffer[0]
    e = katalog.eintrag(json.loads(d["details"]).get("kennung", ""))
    if e is None or [f.name for f in e.felder] != felder:
        erwartet = ", ".join(f.name for f in e.felder) if e else "?"
        return False, f"{name} erwartet die Felder: {erwartet or 'keine'}."
    if len(werte) != len(felder) or any(not w for w in werte):
        return False, "Zu jedem Feld wird genau eine nicht leere Zeile erwartet."
    in_ordnung, meldung = await verbinden.pruefen(e, d["adresse"], dict(zip(felder, werte)))
    if not in_ordnung:
        return False, meldung
    for feld, wert in zip(felder, werte):
        ablage.setzen(module.schluesselname(d["id"], feld), wert)
    db.ausfuehren("UPDATE dienst SET zustand='verbunden' WHERE id=?", (d["id"],))
    return True, f"{name}: {meldung}"


def main() -> int:
    einst = laden()
    befehl = sys.argv[1] if len(sys.argv) > 1 else "start"
    if befehl == "passwort-zuruecksetzen":
        Anmeldung(Datenbank(einst.datenbank)).konto_loeschen()
        print("Konto entfernt. Beim nächsten Aufruf im Browser legst du ein neues Passwort an. Daten und Schlüssel bleiben.")
        return 0
    if befehl == "verbinden":
        teile = sys.argv[2:]
        adresse = ""
        if "--adresse" in teile:
            stelle = teile.index("--adresse")
            adresse, teile = (teile[stelle + 1] if stelle + 1 < len(teile) else ""), teile[:stelle] + teile[stelle + 2:]
        if not teile:
            print("Aufruf: verbinden NAME FELD [FELD …] [--adresse URL]   (Werte zeilenweise über die Eingabe)", file=sys.stderr)
            return 2
        name, felder = teile[0], teile[1:]
        werte = [zeile.strip() for zeile in sys.stdin.read().splitlines() if zeile.strip()] if felder else []
        db = Datenbank(einst.datenbank)
        in_ordnung, meldung = asyncio.run(dienst_verbinden(db, Ablage(db, einst.daten, einst.hauptschluessel), name, felder, werte, adresse))
        print(meldung, file=sys.stdout if in_ordnung else sys.stderr)
        return 0 if in_ordnung else 1
    if befehl == "plan-schluessel":
        if len(sys.argv) != 3 or not re.fullmatch(r"[0-9]{1,9}", sys.argv[2]):
            print("Aufruf: plan-schluessel NR   (die Nummer steht in der Adresse des Plans)", file=sys.stderr)
            return 2
        db = Datenbank(einst.datenbank)
        try:
            schluessel = Ablage(db, einst.daten, einst.hauptschluessel).lesen(f"plan:{int(sys.argv[2])}:ssh")
        except AblageFehler as e:
            print(e, file=sys.stderr)
            return 1
        if schluessel is None:
            print(f"Zu Plan {int(sys.argv[2])} gibt es keinen Schlüssel – er entsteht erst beim Ausführen.", file=sys.stderr)
            return 1
        sys.stdout.write(schluessel)
        return 0
    if befehl == "einstellung":
        if len(sys.argv) != 4 or sys.argv[2] not in ("ich",):
            print("Aufruf: einstellung ich NAME   (dein Name, so wie er bei den geteilten Ausgaben steht)", file=sys.stderr)
            return 2
        Datenbank(einst.datenbank).ausfuehren("INSERT INTO merk (name, wert) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET wert=excluded.wert",
                                              (sys.argv[2], sys.argv[3][:60]))
        print("Gespeichert.")
        return 0
    if befehl in ("eingang-sichern", "eingang-zurueckspielen"):
        from . import eingang
        db = Datenbank(einst.datenbank)
        if befehl == "eingang-sichern":
            zahl, unlesbar = eingang.sichern(db, einst.daten / "eingang", set(sys.stdin.read().split()), sys.stdout.buffer)
            sys.stdout.buffer.flush()
            print(f"{zahl} Originale übertragen." + "".join(f"\nnicht lesbar: {k}" for k in unlesbar), file=sys.stderr)
            return 1 if unlesbar else 0
        neu, repariert, offen = eingang.zurueckspielen(db, eingang.Eingang(db, einst.daten, einst.eingang_max, einst.eingang_frei, 0), sys.stdin.buffer)
        print(f"{neu} neu, {repariert} repariert, {offen} nicht übernommen.")
        return 1 if offen else 0
    if befehl == "yamtrack-helfer":
        import os

        from . import yamtrack
        port = int(os.environ.get("HOMIE_YAMTRACK_PORT", "23751"))
        print(f"Homie {VERSION} – Yamtrack-Helfer auf 127.0.0.1:{port}, Container „{yamtrack.CONTAINER}“", flush=True)
        web.run_app(yamtrack.helfer_app(), host="127.0.0.1", port=port, print=None, access_log=None)
        return 0
    if befehl != "start":
        print("Unbekannter Befehl. Möglich: start, passwort-zuruecksetzen, plan-schluessel, verbinden, einstellung, eingang-sichern, eingang-zurueckspielen, yamtrack-helfer", file=sys.stderr)
        return 2
    print(f"Homie {VERSION} – Datenordner {einst.daten}, Port {einst.port}", flush=True)
    web.run_app(app_bauen(einst), host=einst.bind, port=einst.port, print=None, access_log=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
