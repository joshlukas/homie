"""„Bild des Tages“: wählt aus einem Ordner jeden Tag ein Bild für „Heute“.

Der Ordner wird nur gelesen (im Container nur lesbar eingehängt). Wie die Bilder hineinkommen, ist Homie gleich –
zum Beispiel über die freiwillige Netzwerk-Freigabe aus docker-compose.yml. Jeden Tag ist ein anderes Bild dran,
den ganzen Tag dasselbe; wiederholt wird erst, wenn alle an der Reihe waren. Kommen Bilder dazu oder fallen weg
(ändert sich also die Anzahl), wird neu gemischt. Wird nur ein Bild gegen ein anderes getauscht, bleibt die
Reihenfolge, und das neue Bild kommt an die Stelle des alten.

Damit im breiten Ausschnitt auf „Heute“ niemandem der Kopf fehlt, fragt Homie die Gesichtserkennung von Immich, wo auf
dem Bild Gesichter sind – nur, wenn deren Container auf demselben Rechner läuft (gefunden über docker-lesen; abschaltbar
mit HOMIE_BILD_GESICHTER=0). Das Bild verlässt den Rechner nicht, gemerkt werden nur vier Zahlen je Bild.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
from pathlib import Path

import aiohttp

# Nur Bildarten, die der Browser als Bild zeigt und die nichts ausführen können (kein SVG).
ARTEN = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif", ".avif": "image/avif"}
MAX_BYTES = 30 * 1024 * 1024
MAX_DATEIEN = 5000
ML_IMAGE, ML_PORT = "immich-machine-learning", 3003


def bilder(ordner: Path) -> list[Path]:
    """Alle brauchbaren Bilder im Ordner und seinen Unterordnern, nach Namen sortiert."""
    gefunden: list[Path] = []
    try:
        for p in sorted(ordner.rglob("*")):
            if p.suffix.lower() not in ARTEN or any(teil.startswith(".") for teil in p.relative_to(ordner).parts):
                continue
            if p.is_symlink() or not p.is_file() or not 0 < p.stat().st_size <= MAX_BYTES:
                continue
            gefunden.append(p)
            if len(gefunden) >= MAX_DATEIEN:
                break
    except OSError:
        pass
    return gefunden


def heute(ordner: Path, tag: dt.date) -> Path | None:
    """Das Bild für diesen Tag. Die Tage zählen fortlaufend; je len(alle) Tage sind eine Runde, und jede Runde
    hat ihre eigene, feste Mischung – so kommt in einer Runde jedes Bild genau einmal dran."""
    alle = bilder(ordner)
    if not alle:
        return None
    runde, platz = divmod(tag.toordinal(), len(alle))
    random.Random(f"{runde}:{len(alle)}").shuffle(alle)
    return alle[platz]


def marke(bild: Path, tag: dt.date) -> str:
    """Kurzes Kennzeichen für Tag und Datei – ändert es sich, lädt der Browser das Bild neu."""
    try:
        stand = bild.stat()
    except OSError:
        return ""
    return hashlib.sha256(f"{tag.isoformat()}|{bild.name}|{stand.st_size}|{stand.st_mtime_ns}".encode()).hexdigest()[:16]


def schluessel(bild: Path) -> str:
    """Kennzeichen der Datei, unabhängig vom Tag: darunter merkt sich Homie, wo die Gesichter sind."""
    return "fokus:" + marke(bild, dt.date.min)


def _gedreht(d: bytes) -> bool:
    """Trägt das Foto einen Drehvermerk (EXIF)? Der Browser dreht es dann, die Gesichtserkennung nicht."""
    i = 2
    while d[:2] == b"\xff\xd8" and i + 4 <= len(d) and d[i] == 0xFF and d[i + 1] != 0xDA:
        laenge = int.from_bytes(d[i + 2:i + 4], "big")
        if d[i + 1] == 0xE1 and d[i + 4:i + 10] == b"Exif\0\0":
            e = d[i + 10:i + 2 + laenge]
            art = "big" if e[:2] == b"MM" else "little"
            z = lambda a, n: int.from_bytes(e[a:a + n], art)
            anfang = z(4, 4)
            for k in range(min(z(anfang, 2), 200)):
                if z(anfang + 2 + 12 * k, 2) == 0x112:
                    return z(anfang + 10 + 12 * k, 2) > 1
        i += 2 + max(laenge, 2)
    return False


def ausschnitt(antwort: dict) -> list[float]:
    """Rechteck um die Gesichter als Anteile des Bildes [links, oben, rechts, unten]; leer ohne Gesicht. Winzige im Hintergrund zählen nicht."""
    b, h = float(antwort["imageWidth"]), float(antwort["imageHeight"])
    kaesten = [k["boundingBox"] for k in antwort.get("facial-recognition") or []]
    kaesten = [(k["x1"] / b, k["y1"] / h, k["x2"] / b, k["y2"] / h) for k in kaesten]
    gross = max((k[3] - k[1] for k in kaesten), default=0)
    kaesten = [k for k in kaesten if k[3] - k[1] >= gross / 2]
    if not kaesten:
        return []
    r = [min(k[0] for k in kaesten), min(k[1] for k in kaesten), max(k[2] for k in kaesten), max(k[3] for k in kaesten)]
    r = [round(min(1.0, max(0.0, x)), 4) for x in r]
    return r if r[0] < r[2] and r[1] < r[3] else []


async def gesichter(docker_url: str, bild: Path) -> list[float] | None:
    """Wo auf dem Bild Gesichter sind (siehe ausschnitt). None: gerade nicht zu klären, später noch einmal versuchen."""
    try:
        inhalt = bild.read_bytes()
        if _gedreht(inhalt):
            return []
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
            async with s.get(docker_url + "/containers/json") as r:
                r.raise_for_status()
                liste = await r.json()
            ip = next((n["IPAddress"] for c in liste if ML_IMAGE in c.get("Image", "") and c.get("State") == "running"
                       for n in ((c.get("NetworkSettings") or {}).get("Networks") or {}).values() if n.get("IPAddress")), "")
            if not ip:
                return None
            daten = aiohttp.FormData()
            daten.add_field("entries", json.dumps({"facial-recognition": {"detection": {"modelName": "buffalo_l", "options": {"minScore": 0.6}},
                                                                          "recognition": {"modelName": "buffalo_l"}}}))
            daten.add_field("image", inhalt, filename="bild", content_type="application/octet-stream")
            async with s.post(f"http://{ip}:{ML_PORT}/predict", data=daten, allow_redirects=False) as r:
                r.raise_for_status()
                return ausschnitt(await r.json())
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError):
        return None
