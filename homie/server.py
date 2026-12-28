"""Webserver: Anmeldung, Onboarding, Modul-Menü und eine kleine API. Ohne Anmeldung gibt es nur Login/Einrichtung."""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import time
from html import unescape
from urllib.parse import urlsplit

import aiohttp
import jinja2
from aiohttp import web
from yarl import URL

from . import agenten, assistent, aufgaben, ausfuehren, bildtag, dokumente, eingang, einkauf, gedaechtnis, gesundheit, guide, katalog, lage, meintag, module, plaene, proxmox, verbinden, yamtrack
from .ablage import Ablage, AblageFehler
from .anmeldung import COOKIE, MIN_LAENGE, Anmeldung, passwort_maengel
from .config import PAKET, VERSION, Einstellungen
from .db import Datenbank
from .tag import zone
from .erkundung import Erkundung, letzte, von_hand

OEFFENTLICH = ("/login", "/einrichten")
KOPFZEILEN = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=(self)",
}
K_EINST = web.AppKey("einst", Einstellungen)
K_STAND = web.AppKey("stand", str)
K_DB = web.AppKey("db", Datenbank)
K_ANM = web.AppKey("anmeldung", Anmeldung)
K_ABLAGE = web.AppKey("ablage", Ablage)
K_JINJA = web.AppKey("jinja", jinja2.Environment)
K_ERK = web.AppKey("erkundung", Erkundung)
K_SITZUNG = web.RequestKey("sitzung", object)
K_AGENT = web.RequestKey("agent", str)
K_LAUF = web.AppKey("lauf", dict)
K_LAGE = web.AppKey("lage", lage.Lage)
K_EINGANG = web.AppKey("eingang", eingang.Eingang)
K_AUFTRAEGE = web.AppKey("auftraege", set)      # laufende Übergaben aus dem Eingang an den Notiz-Assistenten
K_AUFGABEN = web.AppKey("aufgaben", aufgaben.Aufgaben)
K_EINKAUF = web.AppKey("einkauf", einkauf.Einkauf)
TEILEN_WEG = "/eingang/teilen"
K_MARKEN = web.AppKey("marken", dict)       # kurzlebige Marken für den Rahmen mit dem eigenen Plan: Marke → gültig bis
K_BRIEFE = web.AppKey("briefe", dict)       # Bremse für den Briefkasten der Gesundheits-App: Absender → Zeitpunkte
K_BRIEFE_OFFEN = web.AppKey("briefe_offen", dict)      # Absender → Lieferungen, die gerade angenommen werden
K_RECHNEN = web.AppKey("rechnen", asyncio.Semaphore)      # höchstens zwei Passwort-Prüfungen zugleich (je 32 MB)
K_SPERRE = web.AppKey("sperre", asyncio.Lock)      # es legt immer nur ein Plan eine VM an (siehe ausfuehren.py)
BRIEFKASTEN = "/api/health-webhook"
BRIEF_SEKUNDEN = 60      # so lange darf eine Lieferung höchstens unterwegs sein
YAMTRACK_WEG = "/api/yamtrack"
AUFGABEN_WEG = "/api/aufgaben"


def _ist_api(request: web.Request) -> bool:
    return request.path.startswith("/api/")


def _adresse(request: web.Request) -> str:
    """Wer fragt – für die Bremse gegen Durchprobieren. Hinter dem eigenen Reverse Proxy kämen sonst alle Geräte
    mit derselben Adresse (der des Proxys) an, und ein Gerät mit falschem Passwort sperrte alle anderen mit aus.
    Darum gilt bei Aufrufen vom Proxy (HOMIE_PROXY) der letzte Eintrag in X-Forwarded-For: den hat der Proxy selbst
    angehängt. Von allen anderen wird die Kopfzeile nicht geglaubt, sonst könnte jeder sich eine neue Adresse ausdenken."""
    fern = request.remote or "?"
    proxys = request.app[K_EINST].proxys
    try:
        if proxys and any(ipaddress.ip_address(fern) in netz for netz in proxys):
            letzter = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
            return str(ipaddress.ip_address(letzter))
    except ValueError:
        pass
    return fern


def _https(request: web.Request) -> bool:
    return request.secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"


@web.middleware
async def kopfzeilen(request: web.Request, handler):
    try:
        antwort = await handler(request)
    except web.HTTPException as e:
        antwort = e
    _sitzung_verlaengern(request, antwort)
    for k, v in KOPFZEILEN.items():
        antwort.headers.setdefault(k, v)
    if antwort.headers.get("X-Frame-Options") == "":      # eine Antwort, die bewusst in Homies eigenem Rahmen erscheinen darf
        del antwort.headers["X-Frame-Options"]
    if request.path.startswith("/static/schrift/"):
        # Der abgeschottete Plan lädt die Schriften „von außen“ (er hat keine eigene Herkunft); Schriften sind kein Geheimnis.
        antwort.headers["Access-Control-Allow-Origin"] = "*"
    if request.path.startswith("/static/"):
        # Skripte und Gestaltung nie ungeprüft aus dem Zwischenspeicher: Sonst läuft nach einem Update eine alte Seite gegen neue Daten.
        # Der Browser fragt kurz nach (ETag) und lädt nur, was sich geändert hat. Schriften ändern sich nicht.
        if request.path.endswith(".webmanifest"):
            antwort.headers["Content-Type"] = "application/manifest+json"
        elif request.path == "/static/sw.js":
            antwort.headers["Service-Worker-Allowed"] = "/eingang"
        elif request.path == "/static/einkauf-sw.js":
            antwort.headers["Service-Worker-Allowed"] = "/"
        antwort.headers["Cache-Control"] = "public, max-age=2592000" if request.path.startswith("/static/schrift/") and request.path.endswith(".woff2") else "no-cache"
    elif "Cache-Control" not in antwort.headers:
        antwort.headers["Cache-Control"] = "no-store"
    if isinstance(antwort, web.HTTPException):
        raise antwort
    return antwort


TEILEN_ABSAGE = """<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Homie – nicht gespeichert</title><link rel="stylesheet" href="/static/homie.css"><main><h1>Nicht gespeichert</h1>
<p>Öffne Homie einmal und teile dann noch einmal.</p><p><a href="/eingang">Homie öffnen</a></p></main></html>"""


@web.middleware
async def herkunft(request: web.Request, handler):
    """Schreibende Aufrufe nur von der eigenen Seite (Schutz vor fremden Webseiten, die Formulare abschicken)."""
    if request.path == TEILEN_WEG:
        # „Teilen“ vom Handy fängt der Service Worker im Gerät ab (static/sw.js). Kommt es hier an, läuft er nicht:
        # immer dieselbe Absage, ohne den Inhalt zu lesen. Der Worker legt nur im Gerät ab; was nicht erkennbar aus der installierten
        # App kommt, sendet die Seite erst nach einer Bestätigung – sonst könnte jede fremde Webseite etwas in den Eingang legen.
        absage = web.Response(text=TEILEN_ABSAGE, content_type="text/html", status=503 if request.method == "POST" else 404)
        absage.force_close()
        return absage
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin is not None:
            if urlsplit(origin).netloc != request.host:
                raise web.HTTPForbidden(text="Aufruf von fremder Seite abgelehnt.")
        elif request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            raise web.HTTPForbidden(text="Aufruf von fremder Seite abgelehnt.")
    return await handler(request)


@web.middleware
async def torwaechter(request: web.Request, handler):
    """Ohne Sitzung ist nichts erreichbar außer Login, Einrichtung und dem Aussehen dieser beiden Seiten."""
    if request.path.startswith("/static/"):
        return await handler(request)
    if request.path == "/agent" or request.path.startswith("/agent/"):
        # Helfende Agenten: eigener Schlüssel, eigene, enge Wege – keine Sitzung, kein Zugriff auf den Rest.
        name = agenten.finden(request.app[K_DB], request.headers.get("Authorization"))
        if name is None:
            return web.json_response({"fehler": "kein gültiger Agenten-Schlüssel"}, status=401)
        request[K_AGENT] = name
        return await handler(request)
    if request.path == "/blueprint/plan/inhalt" and request.method == "GET":
        # Der abgeschottete Rahmen schickt kein Anmelde-Cookie mit. Er weist sich mit einer Marke aus, die Homie
        # dem angemeldeten Nutzer Sekunden vorher ausgestellt hat; sie gilt nur für diesen einen Weg und nur kurz.
        if request.app[K_MARKEN].get(request.query.get("marke", ""), 0) > time.time():
            return await handler(request)
        raise web.HTTPNotFound()
    if request.path == BRIEFKASTEN and request.method == "POST":
        # Die Gesundheits-App am Handy hat keine Anmeldung bei Homie. Sie weist sich mit ihrer Unterschrift aus,
        # die der Notiz-Assistent prüft – ohne Unterschrift nimmt schon Homie nichts an.
        return await handler(request)
    if request.path in (YAMTRACK_WEG, AUFGABEN_WEG) and request.method == "POST":
        # Der Notiz-Assistent trägt Gesehenes und eingesprochene Aufgaben ein. Er weist sich mit dem Schlüssel aus, den Homie für ihn verwahrt.
        return await handler(request)
    anm = request.app[K_ANM]
    sitzung = anm.sitzung_finden(request.cookies.get(COOKIE))
    request[K_SITZUNG] = sitzung
    if request.path in OEFFENTLICH:
        return await handler(request)
    if sitzung is None:
        if _ist_api(request):
            return web.json_response({"fehler": "nicht angemeldet"}, status=401)
        # Nach dem Teilen vom Handy: Die Marke des Geteilten muss die Anmeldung überstehen (static/sw.js, eingang-tor.js).
        geteilt = request.query.get("geteilt", "") if request.path == "/eingang" else ""
        zusatz = f"?geteilt={geteilt}" if eingang.UUID4.fullmatch(geteilt) else ""
        raise web.HTTPSeeOther("/login" + zusatz if anm.eingerichtet() else "/einrichten")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        marke = request.headers.get("X-Homie-CSRF")
        if marke is None and request.content_type in ("application/x-www-form-urlencoded", "multipart/form-data"):
            marke = (await request.post()).get("csrf")
        if not isinstance(marke, str) or not hmac.compare_digest(marke, sitzung.csrf):
            raise web.HTTPForbidden(text="Sicherheitsmarke fehlt oder ist abgelaufen. Seite neu laden.")
    return await handler(request)


def _eigene_seiten(app: web.Application) -> list[dict]:
    """HTML-Dateien im Ordner „seiten“ des Datenordners werden zu zusätzlichen Tabs (z. B. ein eigener Blueprint)."""
    try:
        dateien = sorted(app[K_EINST].seiten.glob("*.html"))
    except OSError:
        return []
    return [{"id": d.stem, "titel": d.stem.replace("-", " ").replace("_", " ").title(), "datei": d}
            for d in dateien[:8] if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", d.stem)]


def _blueprint_tabs(app: web.Application, stand: list) -> list[dict]:
    """Die Bereiche unter dem Menüpunkt „Blueprint“ – nur die, die es bei dieser Installation gibt.

    Nennt der eigene Plan Abschnitte (siehe _plan_teile), werden sie selbst zu Bereichen: ein Menü statt zweier übereinander.
    Homies eigene Bereiche, für die der Plan keinen Abschnitt hat, stehen dahinter."""
    aktiv = {s.modul.id for s in stand if s.aktiv}
    teile = _plan_teile(app)
    tabs = [{"pfad": f"/blueprint/{kennung}", "titel": titel} for kennung, titel in teile.items()]
    if not teile and _plan_datei(app) is not None:
        tabs.append({"pfad": "/blueprint/plan", "titel": "Plan"})
    for kennung, titel, da in (("dienste", "Dienste", True), ("netz", "Netz", "netzplan" in aktiv), ("assistent", "Assistent", "assistent" in aktiv)):
        if da and kennung not in teile:
            tabs.append({"pfad": f"/blueprint/{kennung}", "titel": titel})
    return tabs


def _plan_datei(app: web.Application):
    return next((e["datei"] for e in _eigene_seiten(app) if e["id"] == "blueprint"), None)


def _plan_lesen(app: web.Application) -> str:
    datei = _plan_datei(app)
    try:
        return datei.read_text(encoding="utf-8", errors="replace")[:5_000_000] if datei else ""
    except OSError:
        return ""


def _plan_teile(app: web.Application) -> dict[str, str]:
    """Abschnitte des eigenen Plans, die ein eigener Bereich sein wollen: <section id="keller" data-titel="Keller">.

    Die Kennungen „dienste“, „netz“ und „assistent“ verbinden den Abschnitt mit Homies gleichnamigem Bereich."""
    teile = {}
    for marke in re.findall(r"<section\b[^>]*>", _plan_lesen(app), flags=re.I):
        kennung = re.search(r'\sid="([a-z0-9][a-z0-9-]{0,30})"', marke)
        titel = re.search(r'\sdata-titel="([^"]{1,30})"', marke)
        if kennung and titel and kennung[1] != "plan":
            teile[kennung[1]] = unescape(titel[1])
    return teile


def _plan_marke(app: web.Application) -> str:
    """Kurzlebiger Einlass für den abgeschotteten Rahmen des Plans (siehe torwaechter)."""
    marken, jetzt = app[K_MARKEN], time.time()
    for alt in [m for m, bis in marken.items() if bis < jetzt]:
        del marken[alt]
    marke = secrets.token_urlsafe(24)
    marken[marke] = jetzt + 300
    return marke


def _gesehen_da(app: web.Application) -> bool:
    """„Gesehen“ gibt es nur, wenn die Yamtrack-Datenbank eingehängt ist (und der Abruf dafür freigeschaltet, siehe _ansicht)."""
    return bool(app[K_EINST].yamtrack) and os.path.exists(app[K_EINST].yamtrack)


def _seite(request: web.Request, vorlage: str, status: int = 200, **werte) -> web.Response:
    app = request.app
    sitzung = request.get(K_SITZUNG)
    menue = []
    if sitzung is not None:
        stand = module.stand(app[K_DB], app[K_ABLAGE])
        menue = [s.modul for s in stand if s.aktiv and s.modul.menue and (s.modul.id != "einkauf" or app[K_EINKAUF].liste)]
        if request.path.startswith("/blueprint"):
            werte.setdefault("bp_tabs", _blueprint_tabs(app, stand))
            teil = request.path.removeprefix("/blueprint/")
            if teil in _plan_teile(app):      # Abschnitt des eigenen Plans, der auf diese Seite gehört (_plan_teil.html)
                werte.update(plan_teil=teil, marke=_plan_marke(app))
    html = app[K_JINJA].get_template(vorlage).render(
        version=VERSION, pfad=request.path, menue=menue, gesehen_da=bool(menue) and _gesehen_da(app), csrf=sitzung.csrf if sitzung else "",
        eigene_seiten=[e for e in _eigene_seiten(app) if e["id"] != "blueprint"] if sitzung is not None else [], **werte
    )
    # Jede Fassung der Skripte und der Gestaltung bekommt eine eigene Adresse – ein altes Stück im Browser passt dann nie zur neuen Seite.
    html = re.sub(r'((?:src|href)="/static/[^"?]+\.(?:js|css))"', rf'\1?v={app[K_STAND]}"', html)
    return web.Response(text=html, content_type="text/html", status=status)


def _static_stand() -> str:
    """Kurzer Prüfwert über alle Skripte und Gestaltungsdateien: ändert sich, sobald sich eine davon ändert."""
    h = hashlib.sha256()
    for datei in sorted((PAKET / "static").rglob("*")):
        if datei.suffix in (".js", ".css"):
            h.update(datei.name.encode() + b"\0" + datei.read_bytes())
    return h.hexdigest()[:10]


def _cookie_setzen(request: web.Request, antwort: web.StreamResponse, wert: str) -> None:
    antwort.set_cookie(
        COOKIE, wert, max_age=request.app[K_ANM].dauer, httponly=True, samesite="Lax", secure=_https(request), path="/"
    )


def _sitzung_verlaengern(request: web.Request, antwort: web.StreamResponse) -> None:
    """Verlängert Sitzung und Cookie gemeinsam. Setzt oder löscht die Antwort das Cookie selbst (An- und Abmelden), bleibt es dabei;
    ist sie schon unterwegs, passt keine Kopfzeile mehr hinein – dann holt es der nächste Aufruf nach."""
    sitzung = request.get(K_SITZUNG)
    if sitzung is not None and sitzung.faellig and not antwort.prepared and COOKIE not in antwort.cookies:
        request.app[K_ANM].sitzung_verlaengern(sitzung.kennung)
        _cookie_setzen(request, antwort, request.cookies[COOKIE])


async def _rechnen(app: web.Application, funktion, *werte):
    """Passwort-Hashes sind absichtlich langsam – nicht im Hauptablauf rechnen."""
    async with app[K_RECHNEN]:
        return await asyncio.get_running_loop().run_in_executor(None, funktion, *werte)


# ---------- Einrichtung und Anmeldung ----------

async def einrichten_zeigen(request: web.Request) -> web.Response:
    if request.app[K_ANM].eingerichtet():
        raise web.HTTPSeeOther("/" if request.get(K_SITZUNG) else "/login")
    return _seite(request, "einrichten.html", min_laenge=MIN_LAENGE, fehler=None)


async def einrichten(request: web.Request) -> web.Response:
    anm = request.app[K_ANM]
    if anm.eingerichtet():
        raise web.HTTPSeeOther("/login")
    daten = await request.post()
    passwort, wiederholung = str(daten.get("passwort", "")), str(daten.get("wiederholung", ""))
    fehler = passwort_maengel(passwort, wiederholung)
    if fehler:
        return _seite(request, "einrichten.html", status=400, min_laenge=MIN_LAENGE, fehler=fehler)
    if not await _rechnen(request.app, anm.konto_anlegen, passwort):
        raise web.HTTPSeeOther("/login")
    antwort = web.HTTPSeeOther("/onboarding")
    _cookie_setzen(request, antwort, anm.sitzung_anlegen(request.headers.get("User-Agent", "")))
    raise antwort


async def login_zeigen(request: web.Request) -> web.Response:
    if not request.app[K_ANM].eingerichtet():
        raise web.HTTPSeeOther("/einrichten")
    if request.get(K_SITZUNG):
        raise web.HTTPSeeOther("/")
    return _seite(request, "login.html", fehler=None)


async def login(request: web.Request) -> web.Response:
    anm = request.app[K_ANM]
    if not anm.eingerichtet():
        raise web.HTTPSeeOther("/einrichten")
    passwort, wer = str((await request.post()).get("passwort", "")), _adresse(request)
    warten = anm.gesperrt_sekunden(wer)
    if warten:
        return _seite(request, "login.html", status=429, fehler=f"Zu viele Fehlversuche. Bitte {warten} Sekunden warten.")
    # Schon vor dem Rechnen zählen, ohne await dazwischen: Sonst kämen beliebig viele gleichzeitige Versuche an der Bremse vorbei.
    anm.fehlversuch(wer)
    if not await _rechnen(request.app, anm.passwort_stimmt, passwort):
        return _seite(request, "login.html", status=401, fehler="Das Passwort stimmt nicht.")
    anm.erfolg(wer)
    antwort = web.HTTPSeeOther("/")
    _cookie_setzen(request, antwort, anm.sitzung_anlegen(request.headers.get("User-Agent", "")))
    raise antwort


async def logout(request: web.Request) -> web.Response:
    request.app[K_ANM].sitzung_beenden(request[K_SITZUNG].kennung)
    antwort = web.HTTPSeeOther("/login")
    antwort.del_cookie(COOKIE, path="/")
    raise antwort


# ---------- Seiten ----------

async def start(request: web.Request) -> web.Response:
    app = request.app
    if not _dienste(app):
        raise web.HTTPSeeOther("/onboarding")
    tag_da = any(s.aktiv and s.modul.id == "tag" for s in module.stand(app[K_DB], app[K_ABLAGE]))
    raise web.HTTPSeeOther("/m/tag" if tag_da else "/blueprint")


# Adressen, unter denen Seiten früher erreichbar waren (Lesezeichen, App-Symbol auf dem Handy) → heutige Seite
FRUEHER = {"/mein-tag": "/m/tag", "/index.html": "/m/tag", "/dokumente": "/m/dokumente", "/aufnahme": "/m/aufnahme", "/blueprint.html": "/blueprint",
           "/uebersicht": "/blueprint/dienste", "/s/blueprint": "/blueprint/plan"}


async def frueher(request: web.Request) -> web.Response:
    raise web.HTTPSeeOther(FRUEHER[request.path.rstrip("/") or "/"])


def _geprueft(app: web.Application) -> list[dict]:
    """Die Dienste, deren Zustand Homie beobachtet: alle gefundenen außer den ausgeblendeten."""
    return [k for k in _karten(app) if k["zustand"] != "ignoriert" and k["adresse"]]


async def _lage(app: web.Application) -> dict:
    zugang = _zugang(app, "virtualisierung", ("token-id", "token"))
    # Ein verbundenes Proxmox wird ausführlich gelesen und braucht keine zweite Prüfung, ob es antwortet.
    karten = [k for k in _geprueft(app) if not (zugang and k["adresse"] == zugang[0])]
    return await app[K_LAGE].holen(karten, app[K_EINST].docker_url, zugang)


async def api_lage(request: web.Request) -> web.Response:
    return web.json_response(await _lage(request.app), dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def api_lage_bekannt(request: web.Request) -> web.Response:
    """„Weiß ich“ auf „Heute“: diesen Hinweis nicht mehr zeigen, bis er sich ändert."""
    try:
        kennung = str((await request.json())["id"])
    except (ValueError, KeyError, TypeError):
        kennung = ""
    if not request.app[K_LAGE].stumm(kennung):
        return web.json_response({"ok": False, "fehler": "Diesen Hinweis gibt es nicht mehr."}, status=404)
    return web.json_response({"ok": True})


async def uebersicht(request: web.Request) -> web.Response:
    """Blueprint → Dienste: alle Dienste mit ihrem Zustand in diesem Augenblick (ein lesender Abruf je Dienst)."""
    app = request.app
    karten = _geprueft(app)
    async with lage.pruefsitzung() as s:
        stand, *antworten = await asyncio.gather(_lage(app), *(lage.erreichbar(s, k["adresse"]) for k in karten))
    for k, (da, ms) in zip(karten, antworten):
        k["da"], k["ms"] = da, ms
    karten.sort(key=lambda k: (k["da"], k["zustand"] != "verbunden", k["name"].lower()))
    return _seite(request, "uebersicht.html", dienste=karten, server=stand["server"], da=sum(1 for k in karten if k["da"]),
                  module=[s for s in module.stand(app[K_DB], app[K_ABLAGE]) if s.aktiv and s.modul.menue and not s.modul.kern], letzte=letzte(app[K_DB]))


async def blueprint(request: web.Request) -> web.Response:
    raise web.HTTPSeeOther(_blueprint_tabs(request.app, module.stand(request.app[K_DB], request.app[K_ABLAGE]))[0]["pfad"])


async def blueprint_plan(request: web.Request) -> web.Response:
    """Der eigene Plan am Stück. Besteht er aus Abschnitten mit eigenem Bereich, geht es zum ersten davon."""
    if _plan_datei(request.app) is None:
        raise web.HTTPSeeOther("/blueprint/dienste")
    if teile := _plan_teile(request.app):
        raise web.HTTPSeeOther(f"/blueprint/{next(iter(teile))}")
    return _seite(request, "blueprint_plan.html", marke=_plan_marke(request.app))


async def blueprint_teil(request: web.Request) -> web.Response:
    """Ein Abschnitt des eigenen Plans, zu dem Homie selbst nichts beizutragen hat."""
    if request.path.removeprefix("/blueprint/") not in _plan_teile(request.app):
        raise web.HTTPSeeOther("/blueprint")
    return _seite(request, "blueprint_teil.html")


# Der Plan rechnet mit einem eigenen festen Menü (58 px) über sich. Im Rahmen gibt es das nicht: Homies Menü steht außerhalb.
# Deshalb hier – nach dem Stil der Datei und mit Vorrang – alles zurücknehmen, was Platz für dieses Menü lässt:
# die Sprungleiste klebt ganz oben, reicht über die volle Breite und Abschnitte landen beim Anspringen frei darunter.
PLAN_RAHMEN = """nav.menue { display: none !important; }
body { padding-top: 0 !important; }
.wrap { padding-top: 26px !important; }
.nav { top: 0 !important; background: var(--bg, #2a2b2e) !important; -webkit-backdrop-filter: none !important; backdrop-filter: none !important;
  border-bottom: 0 !important; box-shadow: 0 0 0 100vmax var(--bg, #2a2b2e), 0 1px 0 100vmax rgba(128, 128, 128, .3) !important; clip-path: inset(0 -100vmax -1px); scrollbar-width: none !important; }
.nav::-webkit-scrollbar { display: none; }
section, [id] { scroll-margin-top: 76px !important; }"""

# Ein einzelner Abschnitt steht ohne eigenen Hintergrund und Rand mitten in Homies Seite; alles andere im Plan ist ausgeblendet.
# Sein Farbschema muss dem der Seite gleichen, sonst malt der Browser einen undurchsichtigen Grund dahinter.
PLAN_TEIL = """:root { color-scheme: light !important; }
@media (prefers-color-scheme: dark) { :root { color-scheme: dark !important; } }
html, body { background: none !important; margin: 0 !important; padding: 0 !important; min-height: 0 !important; height: auto !important; overflow: hidden !important; }
nav.menue, .nav, .wrap > :not([data-titel]), [data-titel]:not(#TEIL) { display: none !important; }
.wrap { max-width: none !important; padding: 0 !important; margin: 0 !important; display: block !important; }"""


async def blueprint_plan_inhalt(request: web.Request) -> web.Response:
    """Der eigene, handgeschriebene Plan (seiten/blueprint.html) – als Standbild in Homies Rahmen.

    Er läuft abgeschottet und ohne Skripte. Entfernt werden: Skripte, sein eigenes Menüband, die Verweise auf
    Google Fonts und sein Favicon – die Schriften kommen stattdessen von Homie. Verweise auf andere Seiten bleiben
    und öffnen sich in einem neuen Tab; Bilder darf er von überall laden (img-src *), sonst nichts von außen."""
    inhalt = _plan_lesen(request.app)
    teil, teile = request.query.get("teil", ""), _plan_teile(request.app)
    if not inhalt or (teil and teil not in teile):
        raise web.HTTPNotFound()
    hier = f"{'https' if _https(request) else 'http'}://{request.host}"
    inhalt = re.sub(r"<script\b.*?</script>", "", inhalt, flags=re.S | re.I)
    inhalt = re.sub(r"<nav\b[^>]*class=\"menue\".*?</nav>", "", inhalt, count=1, flags=re.S | re.I)
    inhalt = re.sub(r"<link\b[^>]*(fonts\.googleapis|rel=\"icon\")[^>]*>", "", inhalt, flags=re.I)
    inhalt = re.sub(r"<a\b(?![^>]*\btarget=)([^>]*\bhref=\"https?://)", r'<a target="_blank" rel="noopener noreferrer"\1', inhalt, flags=re.I)
    schrift = (PAKET / "static" / "schrift" / "schrift.css").read_text(encoding="utf-8").replace('url("/static/', f'url("{hier}/static/')
    zusatz = f"<style>{schrift}\n{PLAN_TEIL.replace('TEIL', teil) if teil else PLAN_RAHMEN}\n{PLAN_NUR_DUNKEL if teil and 'prefers-color-scheme' not in inhalt else ''}</style>"
    schotten = "allow-popups allow-popups-to-escape-sandbox"
    if teil:
        # Verweise auf andere Abschnitte führen zu deren Bereich. Damit Homie die Höhe des Abschnitts messen kann (static/plan.js),
        # gilt der Rahmen hier als eigene Herkunft – Skripte bleiben trotzdem doppelt gesperrt (sandbox und default-src 'none').
        inhalt = re.sub(r'href="#([a-z0-9-]+)"', lambda m: f'target="_top" href="{hier}/blueprint/{m[1]}"' if m[1] in teile and m[1] != teil else m[0], inhalt)
        schotten += " allow-same-origin allow-top-navigation-by-user-activation"
    stelle = inhalt.lower().find("</head>")
    if stelle < 0:      # Datei ohne Kopf: hinter die erste Zeile <!doctype …>, davor würde der Browser in den Altmodus schalten
        doctype = re.match(r"\s*<!doctype[^>]*>", inhalt, flags=re.I)
        stelle = doctype.end() if doctype else 0
    inhalt = inhalt[:stelle] + zusatz + inhalt[stelle:]
    return web.Response(text=inhalt, content_type="text/html", headers={
        "Content-Security-Policy": f"sandbox {schotten}; default-src 'none'; style-src 'unsafe-inline'; "
                                   f"img-src * data: blob:; font-src {hier}; frame-ancestors {hier}",
        "X-Frame-Options": ""})


# Ein Plan ohne helle Ansicht (er fragt nie nach dem Farbschema) behält in der hellen Ansicht von Homie seinen dunklen Grund.
PLAN_NUR_DUNKEL = """@media (prefers-color-scheme: light) { body { background: #2a2b2e !important; border-radius: 14px; padding: 16px !important; } }"""


ZURUECK = ('<a href="/" style="position:fixed;z-index:2147483647;left:12px;bottom:12px;padding:9px 16px;border-radius:999px;'
           'background:#262a32;color:#f4f5f7;font:600 13px system-ui,sans-serif;text-decoration:none;box-shadow:0 6px 18px rgba(0,0,0,.45)">'
           '← Zurück zu Homie</a>')


async def eigene_seite(request: web.Request) -> web.Response:
    """Eigene Seite aus dem Datenordner. Sie läuft abgeschottet: Skripte dürfen laufen, kommen aber weder an Homies
    Sitzung noch an seine Schnittstellen, und laden nichts aus dem Internet nach (außer Bildern)."""
    if request.match_info["name"] == "blueprint":
        raise web.HTTPSeeOther("/blueprint/plan")
    seite = next((s for s in _eigene_seiten(request.app) if s["id"] == request.match_info["name"]), None)
    if seite is None:
        raise web.HTTPNotFound()
    try:
        inhalt = seite["datei"].read_text(encoding="utf-8", errors="replace")[:5_000_000]
    except OSError:
        raise web.HTTPNotFound()
    stelle = re.search(r"<body[^>]*>", inhalt, re.I)
    inhalt = inhalt[:stelle.end()] + ZURUECK + inhalt[stelle.end():] if stelle else ZURUECK + inhalt
    return web.Response(text=inhalt, content_type="text/html", headers={
        "Content-Security-Policy": "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; "
                                   "default-src 'unsafe-inline' data: blob:; img-src * data: blob:; frame-ancestors 'none'"})


async def _docker_stand(app: web.Application) -> dict:
    url = app[K_EINST].docker_url
    if not url:
        return {"zustand": "aus", "text": "ausgeschaltet"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as s:
            async with s.get(url + "/_ping") as r:
                if r.status == 200:
                    return {"zustand": "bereit", "text": "bereit (nur lesend)"}
                return {"zustand": "fehler", "text": f"antwortet mit Fehler {r.status}"}
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return {"zustand": "fehler", "text": "nicht erreichbar"}


def _dienste(app: web.Application) -> list[dict]:
    return [
        {**dict(z), "details": json.loads(z["details"] or "{}")}
        for z in app[K_DB].alle("SELECT id, art, name, adresse, zustand, gefunden, details FROM dienst ORDER BY name, adresse")
    ]


def _karten(app: web.Application) -> list[dict]:
    """Gefundene Dienste so aufbereitet, wie die Onboarding-Karten sie brauchen."""
    stand = letzte(app[K_DB]) or {}
    karten = []
    for d in _dienste(app):
        e = katalog.eintrag(d["details"].get("kennung", ""))
        karten.append({
            "id": d["id"], "name": d["name"], "zustand": d["zustand"], "adresse": d["adresse"],
            "geraet": d["details"].get("geraet", ""),
            "beschreibung": e.beschreibung if e else d["art"], "farbe": e.farbe if e else "#8e4ec6",
            "felder": e.felder if e else (), "schaltet_frei": e.schaltet_frei if e else "",
            "von_hand": d["details"].get("quelle") == "hand",
            "unlesbar": d["zustand"] == "verbunden" and any(app[K_ABLAGE].hat(n) and not app[K_ABLAGE].lesbar(n)
                                                            for n in (module.schluesselname(d["id"], f.name) for f in (e.felder if e else ()))),
            "vermisst": bool(stand) and d["details"].get("quelle") != "hand" and d["details"].get("gesehen", 0) < stand.get("zeit", 0),
        })
    return karten


def _beispiele(app: web.Application) -> list[dict]:
    try:
        roh = json.loads(app[K_EINST].beispiele.read_text(encoding="utf-8"))["dienste"]
    except (OSError, ValueError, KeyError):
        return []
    return [{
        "id": 0, "name": d["name"], "zustand": d["zustand"], "adresse": d["adresse"], "geraet": "", "farbe": d.get("farbe", "#8e4ec6"),
        "beschreibung": d["details"].get("beschreibung", ""), "felder": (), "braucht": d["details"].get("braucht", ""),
        "schaltet_frei": d["details"].get("schaltet_frei", ""), "vermisst": False, "von_hand": False,
    } for d in roh]


async def onboarding(request: web.Request, status: int = 200, kartenfehler: dict | None = None, hand: str = "", adresse: str = "",
                     planfehler: str = "", neuer_schluessel: str = "") -> web.Response:
    app = request.app
    beispiel = request.query.get("beispiel") == "1"
    erk = app[K_ERK]
    karten = _beispiele(app) if beispiel else _karten(app)
    return _seite(
        request, "onboarding.html", status=status,
        beispiel=beispiel,
        dienste=[k for k in karten if k["zustand"] != "ignoriert"],
        ignoriert=[k for k in karten if k["zustand"] == "ignoriert"],
        kartenfehler=kartenfehler or {}, ok=request.query.get("ok", ""), hand=hand, adresse=adresse,
        proxmox_da=_zugang(app, "virtualisierung", ("token-id", "token")) is not None,
        plaene=plaene.alle(app[K_DB]), rezepte=plaene.REZEPTE, planfehler=planfehler,
        helfer=agenten.alle(app[K_DB]), neuer_schluessel=neuer_schluessel,
        module=[s for s in module.stand(app[K_DB], app[K_ABLAGE]) if not s.modul.kern and (s.modul.id != "einkauf" or app[K_EINKAUF].liste)],
        docker=await _docker_stand(app),
        erkundung={"laeuft": erk.laeuft, "text": erk.text, "prozent": int(erk.anteil * 100), "fehler": erk.fehler},
        letzte=None if beispiel else letzte(app[K_DB]),
    )


async def erkundung_start(request: web.Request) -> web.Response:
    request.app[K_ERK].starten()
    raise web.HTTPSeeOther("/onboarding")


async def dienst_neu(request: web.Request) -> web.Response:
    adresse = str((await request.post()).get("adresse", ""))
    in_ordnung, meldung = await von_hand(request.app[K_DB], adresse)
    if not in_ordnung:
        return await onboarding(request, 400, hand=meldung, adresse=adresse[:300])
    raise web.HTTPSeeOther("/onboarding#dienste")


def _zugang(app: web.Application, art: str, felder: tuple[str, ...]) -> tuple[str, dict[str, str]] | None:
    """Adresse und Schlüssel des ersten verbundenen Dienstes dieser Art – nur für Aufrufe beim Dienst selbst."""
    for d in _dienste(app):
        if d["art"] == art and d["zustand"] == "verbunden":
            try:
                werte = {f: app[K_ABLAGE].lesen(module.schluesselname(d["id"], f)) for f in felder}
            except AblageFehler:      # der Hauptschlüssel hat gewechselt: wie „Schlüssel fehlt“, das Onboarding sagt es
                continue
            if all(werte.values()):
                return d["adresse"], werte
    return None


async def _seite_dokumente(request: web.Request, modul: module.Modul) -> web.Response:
    """Nur das Gerüst; die Dokumente kommen über /api/dokumente. Das PDF im Leser ist ein Rahmen derselben Seite."""
    return _seite(request, "dokumente.html", modul=modul)


def _archiv(request: web.Request) -> tuple[str, dict[str, str]]:
    aktiv = any(s.aktiv and s.modul.id == "dokumente" for s in module.stand(request.app[K_DB], request.app[K_ABLAGE]))
    zugang = _zugang(request.app, "dokumente", ("token",)) if aktiv else None
    if zugang is None:
        raise web.HTTPNotFound()
    return zugang


async def api_dokumente(request: web.Request) -> web.Response:
    zugang = _archiv(request)
    try:
        daten = await dokumente.alle(zugang[0], zugang[1]["token"])
    except dokumente.DokumenteFehler as e:
        return web.json_response({"fehler": str(e)}, status=502)
    return web.json_response(daten, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def api_dokumente_suche(request: web.Request) -> web.Response:
    zugang, frage = _archiv(request), request.query.get("q", "").strip()[:200]
    if len(frage) < 2:
        return web.json_response({"treffer": []})
    try:
        return web.json_response(await dokumente.volltext(zugang[0], zugang[1]["token"], frage), dumps=lambda o: json.dumps(o, ensure_ascii=False))
    except dokumente.DokumenteFehler as e:
        return web.json_response({"fehler": str(e)}, status=502)


async def dokument_datei(request: web.Request) -> web.Response:
    zugang, laden = _archiv(request), request.query.get("laden") == "1"
    try:
        inhalt, art, name = await dokumente.datei(zugang[0], zugang[1]["token"], int(request.match_info["nr"]), laden)
    except dokumente.DokumenteFehler:
        raise web.HTTPNotFound()
    name = re.sub(r"[^\w.\- ()äöüÄÖÜß]", "_", name)[:120] or "dokument.pdf"
    return web.Response(body=inhalt, content_type=art, headers={
        "Content-Disposition": f"{'attachment' if laden else 'inline'}; filename*=UTF-8''{URL.build(path=name).raw_path}",
        "Cache-Control": "private, max-age=600",
        # Das PDF darf im Leser dieser Seite erscheinen – nirgends sonst.
        "Content-Security-Policy": "frame-ancestors 'self'", "X-Frame-Options": "SAMEORIGIN"})


# Filmplakate kommen von https-Adressen; alles andere bleibt auf Homie selbst beschränkt.
CSP_PLAKATE = KOPFZEILEN["Content-Security-Policy"].replace("img-src 'self' data:", "img-src 'self' data: https:")


async def _seite_tag(request: web.Request, modul: module.Modul) -> web.Response:
    """Die Seite selbst ist nur das Gerüst; ihr Inhalt kommt über /api/tag."""
    return _seite(request, "tag.html", modul=modul)


def _ich(app: web.Application) -> str:
    z = app[K_DB].eine("SELECT wert FROM merk WHERE name='ich'")
    return z["wert"] if z else ""


async def api_tag(request: web.Request) -> web.Response:
    app = request.app
    try:
        tage = int(request.query.get("tage", "7"))
    except ValueError:
        tage = 7
    tage = max(1, min(tage, 400))
    # Der Tagesguide vergleicht mit den letzten Wochen; deshalb wird immer mindestens ein Monat geholt,
    # auch wenn die Seite unten nur einen kürzeren Rückblick zeigt.
    daten, liste, offen = await asyncio.gather(meintag.schnappschuss(
        _zugang(app, "assistent", ("token",)), _zugang(app, "homeassistant", ("token",)), max(tage, 30), _ich(app), app[K_EINST].yamtrack), app[K_AUFGABEN].stand(), app[K_EINKAUF].offen())
    if liste["stand"] == "gestoert":
        daten = {**daten, "fehler": [*daten["fehler"], f"Aufgabenliste nicht lesbar: {liste['grund']}"]}
    daten = {**daten, "aufgabenliste": liste, "termine_erledigt": [z["name"].split(":", 1)[1] for z in app[K_DB].alle("SELECT name FROM merk WHERE name LIKE 'termin:%'")]}
    bild, tag = await _bild_heute(app)
    return web.json_response({**daten, "tage": tage, "einkauf_offen": offen, "guide": guide.erstellen(daten, dt.datetime.now(zone())), "bild": bildtag.marke(bild, tag) if bild else "",
                              "bildfokus": _bildfokus(app, bild)},
                             dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def _bild_heute(app: web.Application):
    tag = dt.datetime.now(zone()).date()
    return await asyncio.get_running_loop().run_in_executor(None, bildtag.heute, app[K_EINST].bilder, tag), tag


def _bildfokus(app: web.Application, bild) -> list | None:
    """Wo die Gesichter sind: [links, oben, rechts, unten], [] ohne Gesicht, None solange unbekannt."""
    z = app[K_DB].eine("SELECT wert FROM merk WHERE name=?", (bildtag.schluessel(bild),)) if bild else None
    return json.loads(z["wert"]) if z else None


async def _bilder_vorbereiten(app: web.Application):
    """Sucht auf dem Bild von heute und dem von morgen die Gesichter, bevor jemand die Seite öffnet."""
    async def runde() -> None:
        while True:
            offen = False
            try:
                tag = dt.datetime.now(zone()).date()
                for t in (tag, tag + dt.timedelta(days=1)):
                    bild = await asyncio.to_thread(bildtag.heute, app[K_EINST].bilder, t)
                    if bild is None or _bildfokus(app, bild) is not None:
                        continue
                    fokus = await bildtag.gesichter(app[K_EINST].docker_url, bild)
                    if fokus is None:
                        offen = True
                    else:
                        app[K_DB].ausfuehren("INSERT OR REPLACE INTO merk (name, wert) VALUES (?, ?)", (bildtag.schluessel(bild), json.dumps(fokus)))
            except Exception as e:  # eine misslungene Runde darf die nächste nicht verhindern
                print(f"Bild des Tages: Gesichter nicht bestimmt ({type(e).__name__})", flush=True)
            await asyncio.sleep(300 if offen else 900)
    lauf = asyncio.create_task(runde()) if app[K_EINST].bild_gesichter and app[K_EINST].docker_url else None
    yield
    if lauf:
        lauf.cancel()
        await asyncio.gather(lauf, return_exceptions=True)


async def api_bild(request: web.Request) -> web.StreamResponse:
    """Das Bild des Tages aus dem Bilder-Ordner. Die Art steht fest (nie HTML oder SVG), geändert wird nichts."""
    bild, _ = await _bild_heute(request.app)
    if bild is None:
        raise web.HTTPNotFound()
    return web.FileResponse(bild, headers={"Content-Type": bildtag.ARTEN[bild.suffix.lower()], "Cache-Control": "private, max-age=86400",
                                           "Content-Disposition": "inline"})


async def api_termin_erledigt(request: web.Request) -> web.Response:
    """Ein eingesprochener Termin ist eingetragen oder braucht keinen Kalendereintrag: nicht mehr danach fragen. Gemerkt wird nur seine Nummer."""
    try:
        kennung = str((await request.json())["id"])
    except (ValueError, KeyError, TypeError):
        kennung = ""
    if not re.fullmatch(r"[0-9]{1,12}", kennung):
        return web.json_response({"ok": False, "fehler": "Ungültige Anfrage."}, status=400)
    request.app[K_DB].ausfuehren("INSERT OR REPLACE INTO merk (name, wert) VALUES (?, ?)", (f"termin:{kennung}", str(int(time.time()))))
    return web.json_response({"ok": True})


async def api_aufgabe_neu(request: web.Request) -> web.Response:
    """Eine in Homie getippte Aufgabe: erst festhalten, dann in Home Assistant eintragen."""
    liste = request.app[K_AUFGABEN]
    try:
        d = await request.json()
        marke, text, faellig = str(d["marke"]), str(d["text"]).strip(), str(d.get("faellig") or "")
    except (ValueError, KeyError, TypeError):
        return web.json_response({"ok": False, "fehler": "Ungültige Anfrage."}, status=400)
    if not aufgaben.MARKE.fullmatch(marke) or not 0 < len(text) <= 500 or (faellig and not aufgaben._tag(faellig)):
        return web.json_response({"ok": False, "fehler": "Text oder Datum fehlt oder ist ungültig."}, status=400)
    if not liste.liste or liste.zugang() is None:
        return web.json_response({"ok": False, "fehler": "Home Assistant ist nicht verbunden."}, status=409)
    liste.annehmen("homie", marke, [{"text": text, "faellig": faellig}])
    await liste.uebertragen()
    return web.json_response({"ok": True, "wartet": len(liste.wartend())})


async def _einkauf_schritte(liste: einkauf.Einkauf, roh, streng: bool = False) -> web.Response:
    """streng: ein einziger abgelehnter Eintrag genügt für „nicht ok“ – für den Assistenten, der Hinweise nicht anzeigen kann."""
    json_antwort = lambda d, status=200: web.json_response(d, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))
    if not liste.liste or liste.zugang() is None:
        return json_antwort({"ok": False, "fehler": "Home Assistant ist nicht verbunden."}, 409)
    schritte = einkauf.pruefen(roh)
    if schritte is None:
        return json_antwort({"ok": False, "fehler": "Ungültige Anfrage."}, 400)
    try:
        erg = await liste.ausfuehren(schritte)
        if erg["abgelehnt"] and streng:
            return json_antwort({"ok": False, "fehler": "Home Assistant hat nicht angenommen: " + ", ".join(erg["abgelehnt"])[:120]}, 502)
        return json_antwort({"ok": True, "stand": "da", "grund": "", **erg})
    except aufgaben.AufgabenFehler as e:
        return json_antwort({"ok": False, "fehler": str(e)}, 502)


async def api_einkauf(request: web.Request) -> web.Response:
    """Lesen (GET) oder Schritte vom Handy ausführen (POST). „ok“ heißt: Es steht so in Home Assistant."""
    liste = request.app[K_EINKAUF]
    if request.method == "POST":
        try:
            roh = (await request.json())["schritte"]
        except (ValueError, KeyError, TypeError):
            roh = None
        return await _einkauf_schritte(liste, roh)
    return web.json_response(await liste.stand(), dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def api_einkauf_foto(request: web.Request) -> web.Response:
    """Foto eines Einkaufszettels: Der Notiz-Assistent liest es vor. Eingetragen wird nichts, das macht erst der Nutzer nach dem Durchsehen."""
    zugang = _zugang(request.app, "assistent", ("token",))
    if zugang is None:
        return web.json_response({"ok": False, "fehler": "Der Notiz-Assistent ist nicht verbunden."}, status=409)
    if request.content_type not in ("image/jpeg", "image/png", "image/webp"):
        return web.json_response({"ok": False, "fehler": "Das ist kein Foto (JPEG, PNG oder WebP)."}, status=415)
    bild = await _roh(request, einkauf.MAX_FOTO)
    if not bild:
        return web.json_response({"ok": False, "fehler": "Das Foto ist leer oder zu groß."}, status=413)
    try:
        eintraege = await assistent.zettel_lesen(zugang[0], zugang[1]["token"], bild, request.content_type)
    except assistent.AssistentFehler as e:
        return web.json_response({"ok": False, "fehler": str(e)}, status=502)
    return web.json_response({"ok": True, "eintraege": eintraege}, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def api_aufgaben(request: web.Request) -> web.Response:
    """Eingesprochene Aufgaben vom Notiz-Assistenten. „ok“ heißt: Homie hat sie sicher und kümmert sich um den Rest.
    Statt „aufgaben“ kann „einkauf“ kommen (Liste aus nr und text; nr ist bei jeder Wiederholung dieselbe): Das geht auf die Einkaufsliste, und „ok“ heißt, dass es dort steht."""
    app, liste = request.app, request.app[K_AUFGABEN]
    if not _ist_assistent(request):
        return web.json_response({"fehler": "nicht angemeldet"}, status=401)
    try:
        d = json.loads(await request.read())      # höchstens 64 KB, das begrenzt schon der Server
    except ValueError:
        d = None
    if isinstance(d, dict) and "einkauf" in d:
        neu = d["einkauf"] if isinstance(d["einkauf"], list) and all(isinstance(e, dict) for e in d["einkauf"]) else []
        return await _einkauf_schritte(app[K_EINKAUF], [{"art": "neu", "nr": e.get("nr"), "text": e.get("text")} for e in neu], streng=True)
    if not liste.liste or liste.zugang() is None:
        return web.json_response({"ok": False, "fehler": "Homie ist nicht mit Home Assistant verbunden."}, status=409)
    try:
        kennung, aufnahme, neu = str(d["kennung"]), str(d["aufnahme"]), d["aufgaben"]
    except (ValueError, KeyError, TypeError):
        return web.json_response({"ok": False, "fehler": "Ungültige Anfrage."}, status=400)
    if (not aufgaben.MARKE.fullmatch(kennung) or not 0 < len(aufnahme) <= 300 or not isinstance(neu, list) or not 0 < len(neu) <= aufgaben.MAX_AUFGABEN
            or not all(isinstance(a, dict) and isinstance(a.get("text"), str) and a["text"].strip() for a in neu)):
        return web.json_response({"ok": False, "fehler": "Ungültige Anfrage."}, status=400)
    zahl = liste.annehmen("notiz", kennung, neu, aufnahme)
    await liste.uebertragen()
    warten = [z for z in liste.wartend() if z["kennung"] == kennung]
    return web.json_response({"ok": True, "neu": zahl, "wartet": len(warten), "grund": warten[0]["fehler"] if warten else ""}, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def _aufgaben_nachtragen(app: web.Application):
    """Holt jede Minute nach, was Home Assistant noch nicht angenommen hat."""
    async def runde() -> None:
        while True:
            try:
                await app[K_AUFGABEN].uebertragen()
            except Exception as e:  # eine misslungene Runde darf die nächste nicht verhindern
                print(f"Aufgaben: Übertragung gescheitert ({type(e).__name__})", flush=True)
            await asyncio.sleep(60)
    lauf = asyncio.create_task(runde())
    yield
    lauf.cancel()
    await asyncio.gather(lauf, return_exceptions=True)


async def api_tag_entscheid(request: web.Request) -> web.Response:
    if request.match_info["art"] == "aufgabe":
        try:
            d = await request.json()
            kennung = str(d["id"])
        except (ValueError, KeyError, TypeError):
            return web.json_response({"ok": False, "fehler": "Ungültige Anfrage."}, status=400)
        if kennung.startswith("ha:"):      # steht in der Liste von Home Assistant; alles andere kennt nur der Assistent
            try:
                await request.app[K_AUFGABEN].entscheiden(kennung[3:], bool(d.get("annehmen")))
            except aufgaben.AufgabenFehler as e:
                return web.json_response({"ok": False, "fehler": str(e)}, dumps=lambda o: json.dumps(o, ensure_ascii=False))
            return web.json_response({"ok": True})
    zugang = _zugang(request.app, "assistent", ("token",))
    if zugang is None:
        return web.json_response({"ok": False, "fehler": "Der Notiz-Assistent ist nicht verbunden."}, status=409)
    try:
        daten = await request.json()
        kennung, annehmen = str(daten["id"])[:80], bool(daten.get("annehmen"))
    except (ValueError, KeyError, TypeError):
        return web.json_response({"ok": False, "fehler": "Ungültige Anfrage."}, status=400)
    in_ordnung, meldung = await assistent.entscheid(zugang[0], zugang[1]["token"], request.match_info["art"], kennung, annehmen)
    meintag._merker.clear()      # die Seite soll die Änderung sofort zeigen
    return web.json_response({"ok": in_ordnung, **({} if in_ordnung else {"fehler": meldung})})


async def _seite_gesundheit(request: web.Request, modul: module.Modul) -> web.Response:
    zugang = _zugang(request.app, "homeassistant", ("token",))
    daten, fehler = None, ""
    try:
        daten = await gesundheit.uebersicht(zugang[0], zugang[1]["token"])
    except gesundheit.GesundheitFehler as e:
        fehler = str(e)
    helfer = _zugang(request.app, "assistent", ("token",))      # freiwillige Ergänzung: langer Verlauf und Trainings
    lang = await assistent.gesundheit(helfer[0], helfer[1]["token"]) if helfer else None
    return _seite(request, "gesundheit.html", status=200 if daten else 502, modul=modul, daten=daten, fehler=fehler, lang=lang, unterband=KOERPER_TABS if lang else [],
                  meldung=request.query.get("meldung", ""))


async def _seite_aufnahme(request: web.Request, modul: module.Modul) -> web.Response:
    """Der große Aufnahmeknopf. Was daraus geworden ist, steht unter Gedächtnis › Notizen."""
    return _seite(request, "aufnahme.html", modul=modul)


async def _seite_assistent(request: web.Request, modul: module.Modul) -> web.Response:
    zugang = _zugang(request.app, "assistent", ("token",))
    daten, fehler = None, ""
    try:
        daten = await assistent.profil_und_nutzung(zugang[0], zugang[1]["token"])
    except assistent.AssistentFehler as e:
        fehler = str(e)
    return _seite(request, "assistent.html", status=200 if daten else 502, modul=modul, daten=daten, fehler=fehler,
                  meldung=request.query.get("meldung", ""))


async def entscheid(request: web.Request) -> web.Response:
    """Der Nutzer nimmt einen Vorschlag des Assistenten an oder lehnt ihn ab. Das ändert Daten im Assistenten."""
    zugang = _zugang(request.app, "assistent", ("token",))
    if zugang is None:
        raise web.HTTPNotFound()
    daten = await request.post()
    art = request.match_info["art"]
    _, meldung = await assistent.entscheid(zugang[0], zugang[1]["token"], art, str(daten.get("id", ""))[:80], daten.get("annehmen") == "ja")
    meintag._merker.clear()      # „Heute“ soll dieselbe Frage nicht noch einmal stellen
    ziel = {"finanzen": "/m/finanzen", "training": "/m/gesundheit", "profil": "/blueprint/assistent"}[art]
    raise web.HTTPSeeOther(str(URL(ziel).with_query(meldung=meldung)))


async def briefkasten(request: web.Request) -> web.Response:
    """Nimmt die Lieferung der Gesundheits-App an und reicht sie unverändert an den Notiz-Assistenten weiter."""
    app = request.app
    signatur, ausweis = request.headers.get("X-Signature", ""), request.headers.get("Authorization", "")
    if not (re.fullmatch(r"sha256=[0-9a-f]{64}", signatur) or re.fullmatch(r"Bearer [\x21-\x7e]{16,200}", ausweis)):
        return web.json_response({"fehler": "Unterschrift fehlt"}, status=401)
    jetzt, wer = time.time(), _adresse(request)
    zeiten = [t for t in app[K_BRIEFE].get(wer, []) if jetzt - t < 60]
    if len(zeiten) >= 30:
        return web.json_response({"fehler": "zu viele Lieferungen"}, status=429)
    offen = app[K_BRIEFE_OFFEN]
    if offen.get(wer, 0) >= 2 or sum(offen.values()) >= 4:      # je Absender weniger als insgesamt: Ein Gerät allein sperrt das Handy nicht aus
        return web.json_response({"fehler": "zu viele Lieferungen gleichzeitig"}, status=503)
    app[K_BRIEFE][wer] = zeiten + [jetzt]
    if len(app[K_BRIEFE]) > 500:
        app[K_BRIEFE].clear()
    offen[wer] = offen.get(wer, 0) + 1
    try:
        return await _lieferung(request, signatur, ausweis)
    finally:
        offen[wer] -= 1
        if not offen[wer]:
            del offen[wer]


async def _lieferung(request: web.Request, signatur: str, ausweis: str) -> web.Response:
    zugang = _zugang(request.app, "assistent", ("token",))
    if zugang is None:
        return web.json_response({"fehler": "Der Notiz-Assistent ist nicht verbunden."}, status=503)
    try:
        async with asyncio.timeout(BRIEF_SEKUNDEN):
            inhalt = await _roh(request, assistent.MAX_LIEFERUNG)
    except TimeoutError:
        return web.json_response({"fehler": "zu langsam"}, status=408)
    if inhalt is None:
        return web.json_response({"fehler": "zu groß"}, status=413)
    if not inhalt:
        return web.json_response({"fehler": "leer"}, status=400)
    status, antwort = await assistent.lieferung_weitergeben(zugang[0], inhalt, signatur, ausweis)
    meintag._merker.clear()
    return web.Response(body=antwort, status=status, content_type="application/json", charset="utf-8")


def _ist_assistent(request: web.Request) -> bool:
    """Weist sich der Aufrufer mit dem Schlüssel des verbundenen Notiz-Assistenten aus?"""
    zugang = _zugang(request.app, "assistent", ("token",))
    ausweis = request.headers.get("Authorization", "")
    return zugang is not None and hmac.compare_digest(ausweis.encode(), f"Bearer {zugang[1]['token']}".encode())


async def api_yamtrack(request: web.Request) -> web.Response:
    """Titel suchen und Gesehenes eintragen – nur für den verbundenen Notiz-Assistenten, nur wenn der Helfer eingeschaltet ist."""
    app = request.app
    if not _ist_assistent(request):
        return web.json_response({"fehler": "nicht angemeldet"}, status=401)
    if not app[K_EINST].yamtrack_helfer:
        return web.json_response({"ok": False, "fehler": "Das Eintragen in Yamtrack ist in Homie nicht eingeschaltet."}, status=503)
    try:
        auftrag = json.loads(await request.read())      # höchstens 64 KB, das begrenzt schon der Server
    except ValueError:
        return web.json_response({"ok": False, "fehler": "kein JSON"}, status=400)
    ergebnis = await yamtrack.auftrag(app[K_EINST].yamtrack_helfer, auftrag)
    meintag._merker.clear()
    return web.json_response(ergebnis, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def _roh(request: web.Request, grenze: int) -> bytes | None:
    """Liest den Inhalt eines Aufrufs bis zur Grenze; None, wenn er größer ist."""
    inhalt = bytearray()
    async for stueck in request.content.iter_chunked(65536):
        inhalt.extend(stueck)
        if len(inhalt) > grenze:
            return None
    return bytes(inhalt)


async def finanzen_import(request: web.Request) -> web.Response:
    """Nimmt einen Kontoauszug (CSV oder Excel) aus dem Browser an und gibt ihn dem Notiz-Assistenten. Homie behält nichts."""
    aktiv = any(s.aktiv and s.modul.id == "finanzen" for s in module.stand(request.app[K_DB], request.app[K_ABLAGE]))
    zugang = _zugang(request.app, "assistent", ("token",)) if aktiv else None
    if zugang is None:
        return web.json_response({"fehler": "Das Modul Geld ist nicht aktiv."}, status=404)
    inhalt = await _roh(request, assistent.MAX_AUSZUG)
    if inhalt is None:
        return web.json_response({"fehler": "Die Datei ist zu groß (höchstens 5 MB)."}, status=413)
    if len(inhalt) < 20:
        return web.json_response({"fehler": "Die Datei ist leer."}, status=400)
    try:
        ergebnis = await assistent.auszug_senden(zugang[0], zugang[1]["token"], inhalt)
    except assistent.AssistentFehler as e:
        return web.json_response({"fehler": str(e)}, status=502)
    meintag._merker.clear()
    return web.json_response({"ok": True, **ergebnis})


async def _seite_finanzen(request: web.Request, modul: module.Modul) -> web.Response:
    zugang = _zugang(request.app, "assistent", ("token",))
    daten, fehler = None, ""
    try:
        daten = await assistent.finanzen(zugang[0], zugang[1]["token"])
    except assistent.AssistentFehler as e:
        fehler = str(e)
    return _seite(request, "finanzen.html", status=200 if daten else 502, modul=modul, daten=daten, fehler=fehler, meldung=request.query.get("meldung", ""))


async def aufnahme_senden(request: web.Request) -> web.Response:
    """Nimmt eine Sprachaufnahme aus dem Browser an und gibt sie an den Notiz-Assistenten weiter. Homie behält nichts."""
    aktiv = any(s.aktiv and s.modul.id == "aufnahme" for s in module.stand(request.app[K_DB], request.app[K_ABLAGE]))
    zugang = _zugang(request.app, "assistent", ("token",)) if aktiv else None
    if zugang is None:
        return web.json_response({"fehler": "Das Modul Aufnahme ist nicht aktiv."}, status=404)
    art = request.content_type
    if not art.startswith(("audio/", "video/")) and art not in ("image/jpeg", "image/png", "image/webp"):
        return web.json_response({"fehler": "Das ist weder eine Tonaufnahme noch ein Foto (JPEG, PNG oder WebP)."}, status=415)
    ton = bytearray()
    async for stueck in request.content.iter_chunked(65536):
        ton.extend(stueck)
        if len(ton) > assistent.MAX_AUFNAHME:
            return web.json_response({"fehler": "Die Aufnahme ist zu groß."}, status=413)
    try:
        name = await assistent.aufnahme_senden(zugang[0], zugang[1]["token"], bytes(ton), request.headers.get("Content-Type", art),
                                               request.headers.get("X-Aufnahme-Zeit", ""))
    except assistent.AssistentFehler as e:
        return web.json_response({"fehler": str(e)}, status=502)
    return web.json_response({"ok": True, "name": name})


async def eingang_seite(request: web.Request) -> web.Response:
    """Ablegen geht immer; die Auswahl, was der Assistent damit tun soll, gibt es nur, wenn er verbunden ist."""
    return _seite(request, "eingang.html", weitergabe=_ist_aktiv(request.app, "aufnahme"), geld=_ist_aktiv(request.app, "finanzen"),
                  grenze=request.app[K_EINST].eingang_max)


def _uebergeben(app: web.Application, kennung: str) -> None:
    aufgabe = asyncio.create_task(_uebergabe(app, kennung))
    app[K_AUFTRAEGE].add(aufgabe)
    aufgabe.add_done_callback(app[K_AUFTRAEGE].discard)


async def _uebergabe(app: web.Application, kennung: str) -> None:
    """Gibt dem Notiz-Assistenten eine Kopie. Wird Homie dabei beendet, bleibt „laeuft“ stehen und gilt beim nächsten Start als unklar."""
    ein = app[K_EINGANG]
    z = await asyncio.to_thread(ein.weiter_nehmen, kennung)
    if z is None:
        return
    stand, text = "fertig", ""
    try:
        zugang = _zugang(app, "assistent", ("token",))
        if zugang is None:
            raise eingang.EingangFehler(409, "Der Notiz-Assistent ist nicht verbunden.")
        inhalt, art = await asyncio.to_thread(ein.weiter_inhalt, z, assistent.MAX_AUFNAHME, gedaechtnis.MAX_NOTIZ)
        await assistent.aufnahme_senden(zugang[0], zugang[1]["token"], inhalt, art, str(z["weiter_zeit"]))
        meintag._merker.clear()
    except eingang.EingangFehler as e:
        stand, text = "gescheitert", str(e)
    except assistent.AssistentFehler as e:
        stand, text = "unklar" if e.unklar else "gescheitert", str(e)
    except Exception as e:  # nie als übergeben melden, was nicht sicher übergeben ist
        print(f"Eingang: Übergabe abgebrochen ({type(e).__name__})", flush=True)
        stand, text = "unklar", "Die Übergabe wurde unerwartet abgebrochen."
    await asyncio.to_thread(ein.weiter_ende, kennung, stand, text)


async def api_eingang_weiter(request: web.Request) -> web.Response:
    kennung = request.match_info["id"]
    try:
        await asyncio.to_thread(request.app[K_EINGANG].weiter_anfordern, kennung, request.match_info["ziel"], request.query.get("trotzdem") == "1")
    except eingang.EingangFehler as e:
        return web.json_response({"ok": False, "fehler": str(e)}, status=e.status)
    _uebergeben(request.app, kennung)
    return web.json_response({"ok": True})


async def api_eingang(request: web.Request) -> web.Response:
    try:
        vor = max(0, int(request.query.get("vor", "0")))
    except ValueError:
        vor = 0
    return web.json_response(await asyncio.to_thread(request.app[K_EINGANG].liste, request.query.get("papierkorb") == "1", min(vor, 2 ** 53)))


async def api_eingang_annehmen(request: web.Request) -> web.Response:
    """Ein Element je Aufruf, Inhalt als Rohdaten. Die Angaben dazu stehen in den Kopfzeilen X-Eingang-…"""
    kopf = lambda n: request.headers.get(f"X-Eingang-{n}", "")
    try:
        groesse = int(kopf("Groesse")) if kopf("Groesse") else request.content_length
        antwort = await request.app[K_EINGANG].annehmen(request.content, kopf("Id"), kopf("Art"), kopf("Quelle"), eingang.name_lesen(kopf("Name")),
                                                        kopf("Mime"), groesse, kopf("Sha256"), kopf("Ziel"), int(kopf("Zeit") or 0))
    except ValueError:
        return web.json_response({"ok": False, "fehler": "Ungültige Anfrage."}, status=400)
    except eingang.EingangFehler as e:
        antwort = web.json_response({"ok": False, "fehler": str(e)}, status=e.status)
        antwort.force_close()        # der Rest des Inhalts wird nicht mehr gelesen
        return antwort
    if kopf("Ziel"):
        _uebergeben(request.app, kopf("Id"))      # tut nichts, wenn der Auftrag schon genommen ist
    return web.json_response(antwort)


async def api_eingang_aendern(request: web.Request) -> web.Response:
    kennung, was, ein = request.match_info["id"], request.match_info["was"], request.app[K_EINGANG]
    if was == "endgueltig":
        gut = await asyncio.to_thread(ein.endgueltig, kennung)
    else:
        gut = await asyncio.to_thread(ein.papierkorb, kennung, was == "loeschen")
    return web.json_response({"ok": True} if gut else {"ok": False, "fehler": "Das gibt es hier nicht mehr."}, status=200 if gut else 404)


async def eingang_original(request: web.Request) -> web.StreamResponse:
    fund = await asyncio.to_thread(request.app[K_EINGANG].original, request.match_info["id"])
    if fund is None:
        raise web.HTTPNotFound()
    return web.FileResponse(fund[0], headers=eingang.download_kopf(fund[1]))


async def _eingang_betreuen(app: web.Application):
    """Räumt beim Start auf und vergleicht danach stündlich einige Dateien mit ihrer Prüfsumme."""
    ein = app[K_EINGANG]
    await asyncio.to_thread(ein.aufraeumen)
    for kennung in await asyncio.to_thread(ein.weiter_wartend):
        _uebergeben(app, kennung)

    async def runde() -> None:
        while True:
            await asyncio.sleep(3600)
            try:
                await asyncio.to_thread(ein.nachpruefen)
            except Exception as e:  # eine misslungene Runde darf die nächste nicht verhindern
                print(f"Eingang: Nachprüfung gescheitert ({type(e).__name__})", flush=True)
    aufgabe = asyncio.create_task(runde())
    yield
    offen = [aufgabe, *app[K_AUFTRAEGE]]
    for a in offen:
        a.cancel()
    await asyncio.gather(*offen, return_exceptions=True)


def _gedaechtnis(request: web.Request) -> tuple[str, str] | None:
    """Adresse und Schlüssel des Gedächtnisses, wenn das Modul aktiv ist."""
    aktiv = any(s.aktiv and s.modul.id == "gedaechtnis" for s in module.stand(request.app[K_DB], request.app[K_ABLAGE]))
    zugang = _zugang(request.app, "assistent", ("token",)) if aktiv else None
    return None if zugang is None else (gedaechtnis.adresse(zugang[0], request.app[K_EINST].gedaechtnis), zugang[1]["token"])


async def _seite_gedaechtnis(request: web.Request, modul: module.Modul) -> web.Response:
    zugang = _gedaechtnis(request)
    return _seite(request, "gedaechtnis.html", modul=modul, stand=await gedaechtnis.stand(*zugang) if zugang else None, unterband=NOTIZ_TABS)


async def gedaechtnis_frage(request: web.Request) -> web.Response:
    """Reicht eine Frage an das Gedächtnis weiter. Homie behält weder Frage noch Antwort."""
    zugang = _gedaechtnis(request)
    if zugang is None:
        return web.json_response({"fehler": "Das Modul Gedächtnis ist nicht aktiv."}, status=404)
    try:
        daten = json.loads(await request.read())
        frage, claude = " ".join(str(daten["frage"]).split()), daten.get("claude") is True
    except (ValueError, KeyError, TypeError):
        return web.json_response({"fehler": "Ungültige Anfrage."}, status=400)
    if not 3 <= len(frage) <= gedaechtnis.MAX_FRAGE:
        return web.json_response({"fehler": "Die Frage ist zu kurz oder zu lang."}, status=400)
    try:
        return web.json_response({"ok": True, **await gedaechtnis.fragen(*zugang, frage, claude)}, dumps=lambda o: json.dumps(o, ensure_ascii=False))
    except assistent.AssistentFehler as e:
        return web.json_response({"fehler": str(e)}, status=502)


async def dokument_vorschau(request: web.Request) -> web.Response:
    zugang = _archiv(request)
    try:
        bild, art = await dokumente.vorschau(zugang[0], zugang[1]["token"], int(request.match_info["nr"]))
    except dokumente.DokumenteFehler:
        raise web.HTTPNotFound()
    return web.Response(body=bild, content_type=art, headers={"Cache-Control": "private, max-age=86400, immutable"})


async def dokument_seite(request: web.Request) -> web.Response:
    """Die erste Seite scharf. Ohne Ergebnis (404) bleibt auf der Seite das Vorschaubild stehen."""
    zugang, kante = _archiv(request), request.query.get("k", "")
    if kante not in map(str, dokumente.KANTEN):
        raise web.HTTPNotFound()
    try:
        bild = await dokumente.seite(zugang[0], zugang[1]["token"], int(request.match_info["nr"]), int(kante))
    except dokumente.DokumenteFehler:
        raise web.HTTPNotFound()
    return web.Response(body=bild, content_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400, immutable"})


def _dienst(request: web.Request) -> dict:
    try:
        nummer = int(request.match_info["id"])
    except ValueError:
        raise web.HTTPNotFound()
    for d in _dienste(request.app):
        if d["id"] == nummer:
            return d
    raise web.HTTPNotFound()


def _schluessel_loeschen(app: web.Application, nummer: int) -> None:
    for name in app[K_ABLAGE].namen():
        if name.startswith(f"dienst:{nummer}:"):
            app[K_ABLAGE].loeschen(name)


async def dienst_verbinden(request: web.Request) -> web.Response:
    app, d = request.app, _dienst(request)
    e = katalog.eintrag(d["details"].get("kennung", ""))
    if e is None:
        raise web.HTTPNotFound()
    daten = await request.post()
    werte = {f.name: str(daten.get(f.name, "")).strip() for f in e.felder}
    if any(not w for w in werte.values()):
        return await onboarding(request, 400, {d["id"]: "Bitte alle Felder ausfüllen."})
    in_ordnung, meldung = await verbinden.pruefen(e, d["adresse"], werte)
    if not in_ordnung:
        return await onboarding(request, 400, {d["id"]: meldung})
    for name, wert in werte.items():
        app[K_ABLAGE].setzen(module.schluesselname(d["id"], name), wert)
    app[K_DB].ausfuehren("UPDATE dienst SET zustand='verbunden' WHERE id=?", (d["id"],))
    raise web.HTTPSeeOther(f"/onboarding?ok={d['id']}#dienst-{d['id']}")


async def dienst_zustand(request: web.Request) -> web.Response:
    """Trennen, ignorieren oder wieder zeigen. Beim Trennen und Ignorieren werden die Schlüssel gelöscht."""
    d, was = _dienst(request), request.match_info["was"]
    neu = {"trennen": "gefunden", "ignorieren": "ignoriert", "zeigen": "gefunden"}[was]
    if was != "zeigen":
        _schluessel_loeschen(request.app, d["id"])
    request.app[K_DB].ausfuehren("UPDATE dienst SET zustand=? WHERE id=?", (neu, d["id"]))
    raise web.HTTPSeeOther("/onboarding")


# ---------- Pläne ----------

async def plan_neu(request: web.Request) -> web.Response:
    app = request.app
    zugang = _zugang(app, "virtualisierung", ("token-id", "token"))
    if zugang is None:
        return await onboarding(request, 400, planfehler="Dafür muss zuerst Proxmox verbunden sein.")
    daten = await request.post()
    try:
        nummer = await plaene.entwerfen(app[K_DB], zugang, str(daten.get("rezept", "")), dict(daten), "dir")
    except plaene.PlanFehler as e:
        return await onboarding(request, 400, planfehler=str(e))
    raise web.HTTPSeeOther(f"/plan/{nummer}")


def _plan(request: web.Request) -> dict:
    p = plaene.einer(request.app[K_DB], int(request.match_info["id"]))
    if p is None or p["zustand"] == "verworfen":
        raise web.HTTPNotFound()
    return p


async def plan_zeigen(request: web.Request) -> web.Response:
    plan = _plan(request)
    zugang = _zugang(request.app, "virtualisierung", ("token-id", "token"))
    befehle = plaene.rechte_befehle(zugang[1]["token-id"], plan["technik"]) if zugang and plan["technik"].get("rechte_fehlen") else []
    eigener = plan["parameter"].get("ssh_schluessel", "")
    return _seite(request, "plan.html", plan=plan, befehle=befehle, eigener=eigener, abdruck=plaene.fingerabdruck(eigener), fehler=request.query.get("fehler", ""))


async def plan_bestaetigen(request: web.Request) -> web.Response:
    """Nur der angemeldete Mensch kommt hierher. Erst jetzt wird an Proxmox geschrieben."""
    app, plan = request.app, _plan(request)
    zugang = _zugang(app, "virtualisierung", ("token-id", "token"))
    if zugang is None or plan["zustand"] != "entwurf" or not plan["machbar"] or plan["technik"].get("rechte_fehlen") \
            or str((await request.post()).get("gelesen", "")) != "ja":
        raise web.HTTPSeeOther(f"/plan/{plan['id']}?fehler=1")
    if plaene.bestaetigen(app[K_DB], plan["id"]):
        ausfuehren.starten(app[K_DB], app[K_ABLAGE], zugang, plan, app[K_SPERRE], **app[K_LAUF])
    raise web.HTTPSeeOther(f"/plan/{plan['id']}")


async def plan_verwerfen(request: web.Request) -> web.Response:
    plaene.verwerfen(request.app[K_DB], _plan(request)["id"])
    raise web.HTTPSeeOther("/onboarding#plaene")


# ---------- Helfende Agenten: Verwaltung (Mensch) und Schnittstelle (Agent) ----------

async def helfer_neu(request: web.Request) -> web.Response:
    name = str((await request.post()).get("name", ""))
    return await onboarding(request, neuer_schluessel=agenten.anlegen(request.app[K_DB], name))


async def helfer_entziehen(request: web.Request) -> web.Response:
    agenten.entziehen(request.app[K_DB], int(request.match_info["id"]))
    raise web.HTTPSeeOther("/onboarding#helfer")


AGENT_REGELN = [
    "Du darfst lesen und Pläne vorschlagen. Bestätigen und ausführen kann nur der Mensch im Dashboard.",
    "Erst lesen (/agent/zustand), dann dem Menschen in einfachen Worten sagen, was du vorschlägst, dann den Plan einreichen.",
    "Frag nie nach Passwörtern oder Schlüsseln und gib keine aus. Schlüssel trägt der Mensch selbst im Dashboard ein.",
]


def _plan_kurz(p: dict) -> dict:
    kurz = {k: p[k] for k in ("id", "titel", "rezept", "zustand", "von", "machbar", "schritte", "pruefung", "grenzen", "protokoll", "ergebnis")}
    return {**kurz, "parameter": {k: v for k, v in p["parameter"].items() if k != "ssh_schluessel"}}


async def agent_start(request: web.Request) -> web.Response:
    return web.json_response({
        "homie": VERSION, "agent": request[K_AGENT], "regeln": AGENT_REGELN,
        "wege": {"GET /agent/zustand": "Module, Dienste, letzte Erkundung, Pläne", "GET /agent/rezepte": "was sich planen lässt",
                 "GET /agent/plaene": "alle Pläne", "POST /agent/plaene": "Plan vorschlagen: {\"rezept\": …, \"parameter\": {…}}"},
    })


async def agent_zustand(request: web.Request) -> web.Response:
    app = request.app
    return web.json_response({
        "version": VERSION,
        "module": [{"id": s.modul.id, "titel": s.modul.titel, "aktiv": s.aktiv, "fehlt": s.fehlt} for s in module.stand(app[K_DB], app[K_ABLAGE])],
        "dienste": [{"id": d["id"], "name": d["name"], "art": d["art"], "zustand": d["zustand"], "adresse": d["adresse"]} for d in _dienste(app)],
        "erkundung": {k: v for k, v in (letzte(app[K_DB]) or {}).items() if k in ("zeit", "geraete", "dienste", "container", "docker")},
        "plaene": [_plan_kurz(p) for p in plaene.alle(app[K_DB])],
    })


async def agent_rezepte(request: web.Request) -> web.Response:
    return web.json_response([{
        "id": r.id, "titel": r.titel, "beschreibung": r.beschreibung,
        "parameter": {"name": "Name der VM (Kleinbuchstaben, Ziffern, Bindestriche)",
                      **{z.name: f"{z.titel}, {z.von}–{z.bis}{' ' + z.einheit if z.einheit else ''}, Standard {z.standard}" for z in r.zahlen}},
    } for r in plaene.REZEPTE])


async def agent_plaene(request: web.Request) -> web.Response:
    return web.json_response([_plan_kurz(p) for p in plaene.alle(request.app[K_DB])])


async def agent_plan_vorschlagen(request: web.Request) -> web.Response:
    app = request.app
    try:
        eingabe = await request.json()
        parameter = dict(eingabe.get("parameter") or {})
    except (ValueError, AttributeError, TypeError):
        return web.json_response({"fehler": "Erwartet wird JSON: {\"rezept\": …, \"parameter\": {…}}"}, status=400)
    if str(parameter.get("ssh_schluessel") or "").strip():      # sonst könnte sich ein Agent selbst Zugang zur neuen VM verschaffen
        return web.json_response({"fehler": "Einen SSH-Schlüssel kann nur der Mensch im Dashboard mitgeben. Bitte ohne ssh_schluessel vorschlagen."}, status=400)
    zugang = _zugang(app, "virtualisierung", ("token-id", "token"))
    if zugang is None:
        return web.json_response({"fehler": "Proxmox ist nicht verbunden. Das kann nur der Mensch im Dashboard tun."}, status=409)
    if len([p for p in plaene.alle(app[K_DB]) if p["zustand"] == "entwurf"]) >= 20:
        return web.json_response({"fehler": "Es gibt schon viele offene Pläne. Bitte erst alte verwerfen lassen."}, status=429)
    try:
        nummer = await plaene.entwerfen(app[K_DB], zugang, str(eingabe.get("rezept", "")), parameter, f"Agent {request[K_AGENT]}")
    except plaene.PlanFehler as e:
        return web.json_response({"fehler": str(e)}, status=400)
    return web.json_response({**_plan_kurz(plaene.einer(app[K_DB], nummer)),
                              "hinweis": "Der Plan ist ein Entwurf. Bitte den Menschen, ihn im Dashboard unter Onboarding → Pläne zu lesen."}, status=201)


def _netzplan(app: web.Application) -> dict:
    db, stand = app[K_DB], letzte(app[K_DB]) or {}
    dienste: dict[str, list[dict]] = {}
    for k, d in zip(_karten(app), _dienste(app)):
        if k["zustand"] != "ignoriert":
            dienste.setdefault(d["details"].get("ip", ""), []).append(k)
    eigene, router = set(stand.get("eigene") or []), stand.get("router")
    geraete = []
    for z in db.alle("SELECT ip, name, mac, ports, sonstiges FROM geraet"):
        ip = z["ip"]
        geraete.append({
            "ip": ip, "name": z["name"], "mac": z["mac"], "ports": json.loads(z["ports"]),
            "dienste": dienste.get(ip, []), "sonstiges": json.loads(z["sonstiges"]),
            "rolle": "Router" if ip == router else "Dieser Rechner" if ip in eigene else "",
        })
    def nach_adresse(ip: str) -> tuple:
        """Adressen der Zahl nach (…2 vor …10); IPv4 vor IPv6, Unlesbares ans Ende statt die Seite abzubrechen."""
        try:
            a = ipaddress.ip_address(ip)
            return a.version, int(a)
        except ValueError:
            return 99, 0
    geraete.sort(key=lambda g: (g["rolle"] != "Router", g["rolle"] != "Dieser Rechner", not g["dienste"], nach_adresse(g["ip"])))
    container = [{**dict(z), "ports": json.loads(z["ports"])} for z in db.alle("SELECT name, image, zustand, ports, stack FROM container ORDER BY stack, name")]
    return {"geraete": geraete, "container": container, "stand": stand, "router": router}


async def modulseite(request: web.Request) -> web.Response:
    kennung = request.match_info["id"]
    for s in module.stand(request.app[K_DB], request.app[K_ABLAGE]):
        if s.modul.id == kennung and s.aktiv and not s.modul.kern:
            if s.modul.ziel:      # gehört zu einem anderen Menüpunkt (Netz, Assistent → Blueprint)
                raise web.HTTPSeeOther(s.modul.ziel)
            if kennung == "einkauf" and request.app[K_EINKAUF].liste:
                return _seite(request, "einkauf.html", modul=s.modul, foto=_zugang(request.app, "assistent", ("token",)) is not None)
            if kennung == "dokumente":
                return await _seite_dokumente(request, s.modul)
            if kennung == "tag":
                return await _seite_tag(request, s.modul)
            if kennung == "gesundheit":
                return await _seite_gesundheit(request, s.modul)
            if kennung == "aufnahme":
                return await _seite_aufnahme(request, s.modul)
            if kennung == "gedaechtnis":
                return await _seite_gedaechtnis(request, s.modul)
            if kennung == "finanzen":
                return await _seite_finanzen(request, s.modul)
    raise web.HTTPNotFound(text="Dieses Modul ist nicht aktiv.")


def _bereich(request: web.Request, kennung: str) -> module.Modul:
    for s in module.stand(request.app[K_DB], request.app[K_ABLAGE]):
        if s.modul.id == kennung and s.aktiv:
            return s.modul
    raise web.HTTPSeeOther("/blueprint/dienste")


NOTIZ_TABS = [{"pfad": "/m/gedaechtnis", "titel": "Fragen"}, {"pfad": "/m/gedaechtnis/notizen", "titel": "Notizen"}]
KOERPER_TABS = [{"pfad": "/m/gesundheit", "titel": "Werte"}, {"pfad": "/m/gesundheit/training", "titel": "Training"}]


def _ansicht(request: web.Request, ansicht: str, titel: str, tabs: list[dict] | None = None) -> web.Response:
    """Eine Ansicht hinter „Heute“ (Notizen, Training, Gesehen): nur das Gerüst, static/ansichten.js zeichnet sie aus /api/tag."""
    antwort = _seite(request, "ansicht.html", ansicht=ansicht, titel=titel, unterband=tabs or [])
    antwort.headers["Content-Security-Policy"] = CSP_PLAKATE
    return antwort


async def notizen(request: web.Request) -> web.Response:
    _aktiv(request, "gedaechtnis")
    return _ansicht(request, "notizen", "Gedächtnis", NOTIZ_TABS)


async def training(request: web.Request) -> web.Response:
    _aktiv(request, "gesundheit")
    return _ansicht(request, "training", "Gesundheit", KOERPER_TABS)


async def gesehen(request: web.Request) -> web.Response:
    if not _gesehen_da(request.app):
        raise web.HTTPNotFound(text="Yamtrack ist nicht eingehängt.")
    return _ansicht(request, "gesehen", "Gesehen")


def _ist_aktiv(app: web.Application, kennung: str) -> bool:
    return any(s.aktiv and s.modul.id == kennung for s in module.stand(app[K_DB], app[K_ABLAGE]))


def _aktiv(request: web.Request, kennung: str) -> None:
    if not _ist_aktiv(request.app, kennung):
        raise web.HTTPNotFound(text="Dieses Modul ist nicht aktiv.")


async def blueprint_netz(request: web.Request) -> web.Response:
    if not _ist_aktiv(request.app, "netzplan") and "netz" in _plan_teile(request.app):
        return await blueprint_teil(request)
    modul = _bereich(request, "netzplan")
    virt, virt_fehler = None, ""
    zugang = _zugang(request.app, "virtualisierung", ("token-id", "token"))
    if zugang:
        try:
            virt = await proxmox.lesen(zugang[0], zugang[1]["token-id"], zugang[1]["token"])
        except proxmox.ProxmoxFehler as e:
            virt_fehler = str(e)
    return _seite(request, "netzplan.html", modul=modul, virt=virt, virt_fehler=virt_fehler, **_netzplan(request.app))


async def blueprint_assistent(request: web.Request) -> web.Response:
    if not _ist_aktiv(request.app, "assistent") and "assistent" in _plan_teile(request.app):
        return await blueprint_teil(request)
    return await _seite_assistent(request, _bereich(request, "assistent"))


# ---------- API (nur angemeldet) ----------

async def api_zustand(request: web.Request) -> web.Response:
    app = request.app
    return web.json_response({
        "version": VERSION,
        "dienste": len(_dienste(app)),
        "module_aktiv": [s.modul.id for s in module.stand(app[K_DB], app[K_ABLAGE]) if s.aktiv],
        "erkundung": {"docker": (await _docker_stand(app))["zustand"]},
    })


async def api_module(request: web.Request) -> web.Response:
    return web.json_response([s.als_dict() for s in module.stand(request.app[K_DB], request.app[K_ABLAGE])])


async def api_dienste(request: web.Request) -> web.Response:
    return web.json_response(_dienste(request.app))


async def api_erkundung(request: web.Request) -> web.Response:
    erk = request.app[K_ERK]
    return web.json_response({"laeuft": erk.laeuft, "text": erk.text, "anteil": erk.anteil, "fehler": erk.fehler,
                              "letzte": letzte(request.app[K_DB])})


async def api_netzplan(request: web.Request) -> web.Response:
    return web.json_response(_netzplan(request.app), dumps=lambda o: json.dumps(o, default=lambda x: x.__dict__))


def app_bauen(einst: Einstellungen, erkundung_ziele: list[str] | None = None, erkundung_ports: tuple[int, ...] | None = None,
              lauf: dict | None = None) -> web.Application:
    app = web.Application(middlewares=[kopfzeilen, herkunft, torwaechter], client_max_size=64 * 1024)
    db = Datenbank(einst.datenbank)
    app[K_EINST] = einst
    app[K_DB] = db
    app[K_ANM] = Anmeldung(db, einst.sitzung_tage)
    app[K_ABLAGE] = Ablage(db, einst.daten, einst.hauptschluessel)
    app[K_ERK] = Erkundung(db, einst.docker_url, erkundung_ziele, erkundung_ports)
    app[K_LAUF] = lauf or {}
    app[K_BRIEFE], app[K_BRIEFE_OFFEN] = {}, {}
    app[K_RECHNEN], app[K_SPERRE] = asyncio.Semaphore(2), asyncio.Lock()
    app[K_STAND] = _static_stand()
    app[K_MARKEN] = {}
    app[K_LAGE] = lage.Lage(app[K_DB])
    app[K_EINGANG] = eingang.Eingang(db, einst.daten, einst.eingang_max, einst.eingang_frei, min(einst.eingang_frei, 1024 ** 3))
    app[K_AUFTRAEGE] = set()
    app.cleanup_ctx.append(_eingang_betreuen)
    app[K_AUFGABEN] = aufgaben.Aufgaben(db, lambda: _zugang(app, "homeassistant", ("token",)), einst.aufgaben_liste)
    app.cleanup_ctx.append(_aufgaben_nachtragen)
    app[K_EINKAUF] = einkauf.Einkauf(db, lambda: _zugang(app, "homeassistant", ("token",)), einst.einkauf_liste)
    app.cleanup_ctx.append(_bilder_vorbereiten)
    plaene.unterbrochene_markieren(db)
    app[K_JINJA] = jinja2.Environment(
        loader=jinja2.FileSystemLoader(PAKET / "templates"), autoescape=True, trim_blocks=True, lstrip_blocks=True
    )
    app.add_routes([
        web.get("/", start),
        web.get("/einrichten", einrichten_zeigen), web.post("/einrichten", einrichten),
        web.get("/login", login_zeigen), web.post("/login", login),
        web.post("/logout", logout),
        web.get("/onboarding", onboarding),
        web.get("/blueprint", blueprint),
        web.get("/blueprint/plan", blueprint_plan),
        web.get("/blueprint/plan/inhalt", blueprint_plan_inhalt),
        web.get("/blueprint/dienste", uebersicht),
        web.get("/blueprint/netz", blueprint_netz),
        web.get("/blueprint/assistent", blueprint_assistent),
        web.get("/blueprint/{teil:[a-z0-9-]+}", blueprint_teil),
        *[web.get(weg + zusatz, frueher) for weg in FRUEHER for zusatz in ("", "/") if not weg.endswith(".html") or not zusatz],
        web.get("/s/{name}", eigene_seite),
        web.post("/m/entscheid/{art:finanzen|training|profil}", entscheid),
        web.get("/m/gedaechtnis/notizen", notizen),
        web.get("/m/gesundheit/training", training),
        web.get("/m/gesehen", gesehen),
        web.get("/m/{id}", modulseite),
        web.get("/api/zustand", api_zustand),
        web.get("/api/module", api_module),
        web.get("/api/dienste", api_dienste),
        web.get("/api/erkundung", api_erkundung),
        web.get("/api/tag", api_tag),
        web.get("/api/lage", api_lage),
        web.post("/api/lage/bekannt", api_lage_bekannt),
        web.get("/api/bild-des-tages", api_bild),
        web.post(BRIEFKASTEN, briefkasten),
        web.post(YAMTRACK_WEG, api_yamtrack),
        web.post(AUFGABEN_WEG, api_aufgaben),
        web.post("/api/tag/aufgabe", api_aufgabe_neu),
        web.get("/api/einkauf", api_einkauf), web.post("/api/einkauf", api_einkauf),
        web.post("/api/einkauf/foto", api_einkauf_foto),
        web.post("/m/finanzen/import", finanzen_import),
        web.get("/api/dokumente", api_dokumente),
        web.get("/api/dokumente/suche", api_dokumente_suche),
        web.get("/m/dokumente/pdf/{nr:\\d+}", dokument_datei),
        web.post("/api/tag/entscheid/termin", api_termin_erledigt),
        web.post("/api/tag/entscheid/{art:finanzen|training|profil|betrag|beleg|kauf|aufgabe}", api_tag_entscheid),
        web.get("/api/netzplan", api_netzplan),
        web.post("/erkundung/start", erkundung_start),
        web.post("/dienst/neu", dienst_neu),
        web.post("/plan/neu", plan_neu),
        web.get("/plan/{id:\\d+}", plan_zeigen),
        web.post("/plan/{id:\\d+}/verwerfen", plan_verwerfen),
        web.post("/plan/{id:\\d+}/bestaetigen", plan_bestaetigen),
        web.post("/helfer/neu", helfer_neu),
        web.post("/helfer/{id:\\d+}/entziehen", helfer_entziehen),
        web.get("/agent", agent_start),
        web.get("/agent/zustand", agent_zustand),
        web.get("/agent/rezepte", agent_rezepte),
        web.get("/agent/plaene", agent_plaene),
        web.post("/agent/plaene", agent_plan_vorschlagen),
        web.post("/m/aufnahme/senden", aufnahme_senden),
        web.get("/eingang", eingang_seite),
        web.get("/api/eingang", api_eingang),
        web.post("/api/eingang/{id:[0-9a-f-]{36}}/weiter/{ziel:notiz|beleg}", api_eingang_weiter),
        web.post("/api/eingang", api_eingang_annehmen),
        web.post("/api/eingang/{id:[0-9a-f-]{36}}/{was:loeschen|wiederherstellen|endgueltig}", api_eingang_aendern),
        web.get("/eingang/{id:[0-9a-f-]{36}}/original", eingang_original),
        web.post("/m/gedaechtnis/frage", gedaechtnis_frage),
        web.get("/m/dokumente/vorschau/{nr:\\d+}", dokument_vorschau),
        web.get("/m/dokumente/seite/{nr:\\d+}", dokument_seite),
        web.post("/dienst/{id}/verbinden", dienst_verbinden),
        web.post("/dienst/{id}/{was:trennen|ignorieren|zeigen}", dienst_zustand),
        web.static("/static", PAKET / "static"),
    ])

    async def aufraeumen(app: web.Application) -> None:
        db.schliessen()

    app.on_cleanup.append(aufraeumen)
    return app
