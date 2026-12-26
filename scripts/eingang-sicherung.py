#!/usr/bin/env python3
"""Holt den Eingang von Homie in einen Ordner auf einem anderen Rechner oder einer anderen Platte. Nur Standardbibliothek.

    eingang-sicherung.py holen ZIEL -- BEFEHL …     z. B. -- ssh dockerrechner docker exec -i homie python -m homie eingang-sichern
    eingang-sicherung.py tar ZIEL > eingang.tar     zum Zurückspielen: … homie eingang-zurueckspielen < eingang.tar

Übertragen wird nur, was fehlt. Jede Datei wird mit ihrer Prüfsumme verglichen, dazu jeden Tag ein Siebtel der vorhandenen.
Was einmal gesichert ist, gilt: Ändert Homie Prüfsumme, Größe oder Platz eines Originals, verliert es Angaben oder ganze
Einträge, bleibt die Sicherung beim alten Stand und meldet einen Fehler. Entfernt wird nur, was in Homie ausdrücklich
endgültig gelöscht wurde. Wurde Homie bewusst neu angefangen, beginnst du mit einem leeren ZIEL.
Ende mit 0 = alles gesichert, sonst 1."""
import datetime
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import threading

PFAD = re.compile(r"[0-9]{4}/[0-9]{2}/([0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})")


def pruefsumme(pfad):
    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while stueck := f.read(1024 * 1024):
            h.update(stueck)
    return h.hexdigest()


def stimmt(pfad, soll):
    for _ in range(2):                       # auch ein Lesefehler kann eine Abweichung vortäuschen
        try:
            if pruefsumme(pfad) == soll:
                return True
        except OSError:
            pass
    return False


def brauchbar(z):
    return (isinstance(z, dict) and isinstance(z.get("id"), str) and z.get("zustand") in ("gespeichert", "fehler", "endgueltig")
            and re.fullmatch(r"[0-9a-f]{64}", str(z.get("sha256")))
            and (z["zustand"] == "endgueltig" or (isinstance(z.get("groesse"), int) and (PFAD.fullmatch(str(z.get("pfad"))) or [None, ""])[1] == z["id"])))


def lesen(ziel):
    """Die eigene Liste, nach Kennung. Ist sie beschädigt, gilt die vorige. Dazu eine Meldung, falls etwas nicht stimmt."""
    meldung = ""
    for name in ("eingang.json", "eingang.json.alt"):
        try:
            zeilen = json.loads((ziel / name).read_text(encoding="utf-8"))
            if not isinstance(zeilen, list) or not all(brauchbar(z) for z in zeilen):
                raise ValueError
            return {z["id"]: z for z in zeilen}, meldung
        except FileNotFoundError:
            continue
        except (ValueError, OSError):
            meldung = "die Liste der Sicherung ist beschädigt, die vorige wurde genommen"
    return {}, meldung and "die Liste der Sicherung ist nicht lesbar"


def liste_schreiben(ziel, eintraege):
    daten = json.dumps(list(eintraege.values()), ensure_ascii=False).encode()
    neu, da = ziel / "eingang.json.neu", ziel / "eingang.json"
    with open(neu, "wb") as f:
        f.write(daten)
        f.flush()
        os.fsync(f.fileno())
    if not stimmt(neu, hashlib.sha256(daten).hexdigest()):
        raise OSError("Liste nicht fehlerfrei geschrieben")
    try:                                     # nur eine lesbare Liste darf die vorige ablösen
        if all(brauchbar(z) for z in json.loads(da.read_text(encoding="utf-8"))):
            os.replace(da, ziel / "eingang.json.alt")
    except (ValueError, OSError):
        pass
    os.replace(neu, da)


def zusammenfuehren(alt, neu, fehler):
    """Altes behält recht: Übernommen werden neue Einträge, geänderte Angaben und ausdrückliche Löschungen."""
    ergebnis = {}
    for k, a in alt.items():
        n = neu.get(k)
        if a["zustand"] == "endgueltig" or (n and n.get("zustand") in ("uebertragung", "loeschen")):
            ergebnis[k] = a
        elif n is None:
            fehler.append(f"in Homie verschwunden, Sicherung behalten: {k}")
            ergebnis[k] = a
        elif not brauchbar(n):
            fehler.append(f"unbrauchbare Angaben von Homie, Sicherung behalten: {k}")
            ergebnis[k] = a
        elif n["zustand"] == "endgueltig":
            if n["sha256"] == a["sha256"]:
                ergebnis[k] = n
            else:
                fehler.append(f"Löschung passt nicht zum Original, Sicherung behalten: {k}")
                ergebnis[k] = a
        elif any(n[f] != a[f] for f in ("sha256", "groesse", "pfad")):
            fehler.append(f"Homie nennt für ein Original andere Werte, Sicherung behalten: {k}")
            ergebnis[k] = a
        elif n["quelle"] == "gefunden" != a["quelle"]:
            fehler.append(f"Homie hat die Angaben verloren, Sicherung behalten: {k}")
            ergebnis[k] = a
        else:
            ergebnis[k] = n
    for k, n in neu.items():
        if k not in alt and n.get("zustand") not in ("uebertragung", "loeschen"):
            if brauchbar(n):
                ergebnis[k] = n
            else:
                fehler.append(f"unbrauchbare Angaben von Homie: {k}")
    return ergebnis


def holen(ziel, befehl):
    fehler, neu, geprueft = [], 0, 0
    dateien = ziel / "dateien"
    dateien.mkdir(exist_ok=True)
    for rest in dateien.rglob("*.part"):
        rest.unlink()
    alt, meldung = lesen(ziel)
    if meldung:
        fehler.append(meldung)
    heute = datetime.date.today().toordinal() % 7
    da = set()
    for k, z in alt.items():
        if z["zustand"] == "endgueltig":
            continue
        datei = dateien / z["pfad"]
        if not datei.is_file():
            continue
        if int(k[:8], 16) % 7 == heute or datei.stat().st_size != z["groesse"]:
            geprueft += 1
            if not stimmt(datei, z["sha256"]):
                print(f"Kopie beschädigt, wird neu geholt: {k}")
                os.replace(datei, datei.with_name(datei.name + ".beschaedigt"))
                continue
        da.add(k)
    p = subprocess.Popen(befehl, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def melden():
        try:
            p.stdin.write("\n".join(sorted(da)).encode())
            p.stdin.close()
        except OSError:
            pass
    threading.Thread(target=melden, daemon=True).start()
    ergebnis = None
    try:
        with tarfile.open(fileobj=p.stdout, mode="r|") as tar:
            for teil in tar:
                if teil.name == "eingang.json" and ergebnis is None:
                    ergebnis = zusammenfuehren(alt, {str(z["id"]): z for z in json.loads(tar.extractfile(teil).read())}, fehler)
                    # sofort, nicht erst am Ende: Bricht eine lange Übertragung ab, macht die nächste dort weiter
                    liste_schreiben(ziel, ergebnis)
                    nach_pfad = {z["pfad"]: z for z in ergebnis.values() if z["zustand"] != "endgueltig"}
                    continue
                z = nach_pfad.get(teil.name) if ergebnis is not None else None
                if z is None or not teil.isfile():
                    fehler.append(f"unerwarteter Inhalt: {teil.name[:60]}")
                    continue
                datei = dateien / z["pfad"]
                datei.parent.mkdir(parents=True, exist_ok=True)
                part = datei.with_name(datei.name + ".part")
                with open(part, "wb") as f:
                    inhalt = tar.extractfile(teil)
                    while stueck := inhalt.read(1024 * 1024):
                        f.write(stueck)
                    f.flush()
                    os.fsync(f.fileno())
                if stimmt(part, z["sha256"]):
                    os.replace(part, datei)
                    neu += 1
                else:
                    part.unlink()
                    fehler.append(f"kam nicht unverändert an: {z['id']}")
    except (tarfile.TarError, OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        fehler.append(f"Übertragung abgebrochen ({type(e).__name__})")
    p.stdout.close()
    if p.wait() != 0:
        fehler.append(f"Homie antwortet mit Fehler {p.returncode}")
    if ergebnis is None:
        fehler.append("keine Liste bekommen, Sicherung unverändert")
    else:
        weg = {k for k, z in ergebnis.items() if z["zustand"] == "endgueltig"}
        for datei in dateien.glob("*/*/*"):
            if datei.name.split(".")[0] in weg:
                datei.unlink()
        fehler += [f"ohne heile Kopie: {k}" for k, z in ergebnis.items() if z["zustand"] != "endgueltig" and not (dateien / z["pfad"]).is_file()]
    print(f"{neu} neu, {len(da)} schon da, {geprueft} nachgeprüft, {len(set(fehler))} Fehler")
    for f in sorted(set(fehler))[:20]:
        print(f"  {f}")
    return 1 if fehler else 0


def als_tar(ziel):
    eintraege, meldung = lesen(ziel)
    if meldung:
        print(meldung, file=sys.stderr)
    if not eintraege:
        print("Keine lesbare Liste, nichts zum Zurückspielen.", file=sys.stderr)
        return 1
    fehlt = 0
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as tar:
        neu = ziel / "eingang.json"
        if meldung or not neu.is_file():
            neu = ziel / "eingang.json.alt"
        tar.add(neu, "eingang.json")
        for z in eintraege.values():
            if z["zustand"] != "endgueltig":
                if (ziel / "dateien" / z["pfad"]).is_file():
                    tar.add(ziel / "dateien" / z["pfad"], z["pfad"], recursive=False)
                else:
                    fehlt += 1
    if fehlt:
        print(f"{fehlt} Originale fehlen in der Sicherung.", file=sys.stderr)
    return 1 if fehlt or meldung else 0


if __name__ == "__main__":
    os.umask(0o077)                          # die Kopien gehen andere Konten auf diesem Rechner nichts an
    a = sys.argv[1:]
    if len(a) >= 4 and a[0] == "holen" and a[2] == "--" and pathlib.Path(a[1]).is_dir():
        sys.exit(holen(pathlib.Path(a[1]), a[3:]))
    if len(a) == 2 and a[0] == "tar" and pathlib.Path(a[1]).is_dir():
        sys.exit(als_tar(pathlib.Path(a[1])))
    sys.exit(__doc__)
