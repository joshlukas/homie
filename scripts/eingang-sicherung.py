#!/usr/bin/env python3
"""Holt den Eingang von Homie in einen Ordner auf einem anderen Rechner oder einer anderen Platte. Nur Standardbibliothek.

    eingang-sicherung.py holen ZIEL -- BEFEHL …     z. B. -- ssh dockerrechner docker exec -i homie python -m homie eingang-sichern
    eingang-sicherung.py tar ZIEL > eingang.tar     zum Zurückspielen: … homie eingang-zurueckspielen < eingang.tar

Übertragen wird nur, was fehlt. Jede Datei wird mit ihrer Prüfsumme verglichen, dazu jeden Tag ein Siebtel der vorhandenen.
Entfernt wird nur, was in Homie endgültig gelöscht wurde. Ende mit 0 = alles gesichert, sonst 1."""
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
    return any(pruefsumme(pfad) == soll for _ in range(2))       # auch ein Lesefehler kann eine Abweichung vortäuschen


def lesen(ziel):
    try:
        return json.loads((ziel / "eingang.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def schreiben(pfad, daten):
    neu = pfad.with_name(pfad.name + ".neu")
    with open(neu, "wb") as f:
        f.write(daten)
        f.flush()
        os.fsync(f.fileno())
    os.replace(neu, pfad)


def holen(ziel, befehl):
    fehler, neu, geprueft = [], 0, 0
    dateien = ziel / "dateien"
    dateien.mkdir(exist_ok=True)
    for rest in dateien.rglob("*.part"):
        rest.unlink()
    heute = datetime.date.today().toordinal() % 7
    da = set()
    for z in lesen(ziel):
        datei = dateien / z["pfad"]
        if not PFAD.fullmatch(z["pfad"]) or not datei.is_file():
            continue
        if int(z["id"][:8], 16) % 7 == heute or datei.stat().st_size != z["groesse"]:
            geprueft += 1
            if not stimmt(datei, z["sha256"]):
                print(f"Kopie beschädigt, wird neu geholt: {z['id']}")
                os.replace(datei, datei.with_name(datei.name + ".beschaedigt"))
                continue
        da.add(z["id"])
    p = subprocess.Popen(befehl, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def melden():
        try:
            p.stdin.write("\n".join(sorted(da)).encode())
            p.stdin.close()
        except BrokenPipeError:
            pass
    threading.Thread(target=melden, daemon=True).start()
    liste, zeilen = None, {}
    try:
        with tarfile.open(fileobj=p.stdout, mode="r|") as tar:
            for teil in tar:
                if teil.name == "eingang.json" and liste is None:
                    liste = tar.extractfile(teil).read()
                    zeilen = {z["pfad"]: z for z in json.loads(liste) if z["pfad"]}
                    continue
                z = zeilen.get(teil.name)
                if z is None or not teil.isfile() or not PFAD.fullmatch(teil.name):
                    fehler.append("unerwarteter Inhalt")
                    continue
                datei = dateien / teil.name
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
    except (tarfile.TarError, OSError, ValueError) as e:
        fehler.append(f"Übertragung abgebrochen ({type(e).__name__})")
    p.stdout.close()
    if p.wait() != 0:
        fehler.append(f"Homie antwortet mit Fehler {p.returncode}")
    if liste is None:
        fehler.append("keine Liste bekommen")
    elif not any(f.startswith(("Übertragung", "Homie")) for f in fehler):
        # Homie ohne Einträge, obwohl hier welche liegen? Dann eher ein leerer Neuanfang als eine Löschung: nichts anfassen.
        if lesen(ziel) and not json.loads(liste):
            fehler.append("Homies Eingang ist leer, die Sicherung bleibt wie sie ist")
        else:
            schreiben(ziel / "eingang.json", liste)
            weg = {z["id"] for z in json.loads(liste) if z["zustand"] == "endgueltig"}
            for datei in dateien.glob("*/*/*"):
                if datei.name.split(".")[0] in weg:
                    datei.unlink()
            for z in zeilen.values():
                if z["zustand"] == "gespeichert" and not (dateien / z["pfad"]).is_file():
                    fehler.append(f"fehlt in der Sicherung: {z['id']}")
    print(f"{neu} neu, {len(da)} schon da, {geprueft} nachgeprüft, {len(set(fehler))} Fehler")
    for f in sorted(set(fehler))[:20]:
        print(f"  {f}")
    return 1 if fehler else 0


def als_tar(ziel):
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as tar:
        tar.add(ziel / "eingang.json", "eingang.json")
        for z in lesen(ziel):
            if PFAD.fullmatch(z["pfad"]) and (ziel / "dateien" / z["pfad"]).is_file():
                tar.add(ziel / "dateien" / z["pfad"], z["pfad"], recursive=False)
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 4 and a[0] == "holen" and a[2] == "--" and pathlib.Path(a[1]).is_dir():
        sys.exit(holen(pathlib.Path(a[1]), a[3:]))
    if len(a) == 2 and a[0] == "tar" and pathlib.Path(a[1]).is_dir():
        sys.exit(als_tar(pathlib.Path(a[1])))
    sys.exit(__doc__)
