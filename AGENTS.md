# Hinweise für helfende Agenten

Homie braucht keinen Agenten: Installation und Einrichtung laufen über die README und das Dashboard. Wenn dich jemand trotzdem um Hilfe bittet (Claude Code, Codex o. Ä.), gilt:

## Reihenfolge

1. **Erst nur lesen.** Sieh dir an, was da ist: README, `docker-compose.yml`, laufende Container, Protokolle. Ändere nichts.
2. **Plan zeigen.** Sag in einfachen Worten, was du tun willst, was sich dadurch ändert und wie es rückgängig geht. Warte auf ein Ja.
3. **Dann bauen.** Nur das Besprochene. Danach prüfen und ehrlich berichten, was geprüft wurde und was nicht.

## Schnittstelle für Agenten

Der Mensch erzeugt im Dashboard unter *Onboarding → Helfende Agenten* einen Schlüssel für dich (`hm_…`). Damit kannst du lesen und Pläne vorschlagen – mehr nicht:

```bash
curl -H "Authorization: Bearer $HOMIE_AGENT" http://<adresse>:8090/agent            # Regeln und Wege
curl -H "Authorization: Bearer $HOMIE_AGENT" http://<adresse>:8090/agent/zustand    # Module, Dienste, Pläne
curl -H "Authorization: Bearer $HOMIE_AGENT" http://<adresse>:8090/agent/rezepte    # was sich planen lässt
curl -H "Authorization: Bearer $HOMIE_AGENT" -H "Content-Type: application/json" \
     -d '{"rezept": "docker-vm", "parameter": {"name": "beispiel", "ram_gb": 2}}' http://<adresse>:8090/agent/plaene
```

Ein vorgeschlagener Plan ist ein Entwurf. Lesen, bestätigen und ausführen kann ihn nur der Mensch im Dashboard. Über diese Schnittstelle bekommst du nie Schlüssel zu sehen, kannst nichts verbinden, nichts erkunden und nichts ändern. Den Schlüssel selbst behandelst du wie jedes Geheimnis: nicht ausgeben, nicht in Dateien des Repositorys schreiben.

## Schlüssel und Privates

- **Keine Schlüssel im Chat.** Frag nie nach Passwörtern oder Tokens und gib nie welche aus. Der Mensch trägt sie selbst im Dashboard oder in Portainer ein.
- Lies den Datenordner (`/data`, Volume `homie-daten`) nicht aus und zeig seinen Inhalt nicht an. `docker inspect` und `docker compose config` können Geheimnisse anzeigen – nur gefiltert bzw. mit `-q` verwenden.
- Ins Repository gehören nur Programm und Beispielkonfiguration: keine echten Adressen, Namen, Geräte, Schlüssel. Vor jedem Commit `scripts/privat-pruefung.sh WOERTERDATEI` ausführen, vor jedem Push mit `--push`. Die Wörterdatei gehört dem Menschen und liegt nie im Repository; neue Bilder von Hand ansehen.

## Grenzen

- Homie bleibt im Heimnetz. Keine Portfreigaben, keine Tunnel, keine Cloud-Dienste ohne ausdrücklichen Auftrag.
- Bestehende Dienste im Netz werden nur gelesen. Ausnahme in Home Assistant: die eine Aufgabenliste (`HOMIE_AUFGABEN_LISTE`) und die eine Einkaufsliste (`HOMIE_EINKAUF_LISTE`); gelöscht wird in beiden nie. Anlegen, Ändern oder Löschen von VMs, Containern und Daten nur nach bestätigtem Plan.
- Homies Docker-Zugriff bleibt lesend und über den Zwischendienst `docker-lesen`. Den Docker-Socket nicht direkt in `homie` einhängen. Die einzige schreibende Stelle ist der abschaltbare Dienst `yamtrack-helfer` (von Haus aus aus): Er führt nur sein festes Programm im Yamtrack-Container aus – nicht um weitere Aufträge erweitern.

## Aufbau des Programms

| Datei | Aufgabe |
|---|---|
| `homie/server.py` | Webserver, Seiten, API; der „Torwächter“ lässt ohne Anmeldung nichts durch |
| `homie/anmeldung.py` | Konto, Passwort-Prüfwert (scrypt), Sitzungen |
| `homie/ablage.py` | verschlüsselte Ablage für Schlüssel (AES-256-GCM) |
| `homie/module.py` | Modul-Register: was jedes Modul braucht |
| `homie/katalog.py` | bekannte Dienste: Erkennungsmerkmal, nötige Schlüssel, was sie freischalten |
| `homie/erkundung.py` | Erkundung des Heimnetzes, nur lesend |
| `homie/verbinden.py` | Schlüssel beim Dienst prüfen, bevor er abgelegt wird |
| `homie/meintag.py` | trägt für „Heute“ alles in einer Antwort zusammen (`/api/tag`); die Seite dazu ist `static/mein-tag.js`. Notizen, Trainingskalender und Gesehenes zeichnet `static/ansichten.js` aus demselben Abruf |
| `homie/gesundheit.py`, `homie/tag.py` | Modul Gesundheit: liest Home Assistant; `tag.py` liefert nur die Zeitzone |
| `homie/assistent.py` | Module Aufnahme, Geld, Assistent: lesen den Notiz-Assistenten; geben neue Aufnahmen, Kontoauszüge und Entscheidungen zu Vorschlägen an ihn weiter (`static/hochladen.js`) |
| `homie/gedaechtnis.py` | Modul Gedächtnis: reicht Fragen an den Gedächtnis-Dienst des Notiz-Assistenten weiter (`/api/frage`, `/api/stand`) ; speichert nichts. Nach außen (Claude) geht eine Frage nur, wenn der Nutzer den Knopf dafür drückt; die Seite dazu ist `static/gedaechtnis.js` |
| `homie/dokumente.py` | Modul Dokumente: liest Paperless-ngx (nur lesend, nichts wird gespeichert) und zeichnet mit `pdftoppm` die erste Seite scharf; die Seite dazu ist `static/dokumente.js` |
| `homie/eingang.py` | Eingang: nimmt Texte, Links und Dateien an (`/api/eingang`) und bewahrt die Originale unverändert unter `/data/eingang`. „Gespeichert“ erst nach Schreiben, Sichern und erneutem Lesen; Aufräumen beim Start, danach laufend Vergleich mit der Prüfsumme. Originale nie ändern, Downloads nie im Browser anzeigen. Kopien an den Notiz-Assistenten nur auf Wunsch und nie von selbst ein zweites Mal (er bucht daraus). Im Browser: `static/eingang.js` (Warteschlange, Ziehen), `static/eingang-seite.js` (die Seite), `static/eingang-lager.js` (Lager im Gerät), `static/sw.js` (nimmt „Teilen“ an) |
| `homie/guide.py` | Tagesguide für „Heute“: zieht aus dem Schnappschuss mit festen Regeln Schlüsse (Hinweise, Agenda, Ampeln). Kein Sprachmodell; jede Regel schweigt, wenn ihre Daten fehlen. Neue Regeln brauchen einen Test in `tests/test_grundgeruest.py` |
| `homie/bildtag.py` | Bild des Tages: wählt täglich ein Bild aus dem nur lesbar eingehängten Ordner `/bilder`; ausgeliefert unter `GET /api/bild-des-tages` mit fester Bildart (nie HTML oder SVG) |
| `homie/yamtrack.py` | Gesehenes in Yamtrack eintragen: Prüfung der Aufträge und der kleine Helfer mit Docker-Zugang (`python -m homie yamtrack-helfer`) |
| `homie/aufgaben.py` | Aufgabenliste: maßgeblich ist eine Liste in Home Assistant. Liest, hakt ab, trägt Neues ein; Neues steht zuerst in Homies Datenbank und gilt erst als übertragen, wenn es in der Liste wieder zu lesen ist. Gelöscht wird dort nie |
| `homie/einkauf.py` | Einkaufsliste: maßgeblich ist eine Liste in Home Assistant, Homie hält keinen eigenen Bestand. Merkt sich nur die Nummern ausgeführter Schritte, damit eine Wiederholung nach Funkloch nichts doppelt tut; nach jedem Schreiben wird nachgelesen. Gelöscht wird nie |
| `homie/lage.py` | Serverlage für „Heute“ und Blueprint: prüft lesend Dienste, Container und Proxmox (`/api/lage`); „Weiß ich“ schaltet einen Hinweis stumm, bis er sich ändert |
| `homie/proxmox.py` | Proxmox lesen (VMs, Container, Speicher) |
| `homie/plaene.py` | Pläne entwerfen und prüfen; enthält bewusst keinen schreibenden Aufruf |
| `homie/ausfuehren.py` | einzige Stelle, die an Proxmox schreibt: legt nach Bestätigung genau eine neue VM an, löscht nie |
| `homie/startscheibe.py` | Einrichtungsanweisung für die neue VM als kleines CD-Abbild |
| `homie/agenten.py` | Schlüssel für helfende Agenten, Wege unter `/agent/…` |
| `homie/db.py`, `homie/config.py` | Datenbank im Datenordner, Einstellungen |
| `tests/` | `python -m unittest discover -s tests -v` muss vor jeder Änderung und danach grün sein |

Das Menü ist für alle Seiten dasselbe: Vorlage `templates/_menue.html`, Aussehen `static/menue.css` (wird überall zuletzt geladen). Neue Seiten binden beides ein. Vorn stehen nur die Seiten für jeden Tag (`platz="haupt"` in `module.py`), alles andere unter „Mehr“. „Heute“ soll auf einen Handybildschirm passen: nichts ergänzen, was dort nicht täglich gebraucht wird.

Neue Seiten und API-Wege sind automatisch geschützt. Öffentlich sind nur die in `OEFFENTLICH` genannten Wege, der Briefkasten `POST /api/health-webhook` (nimmt nur unterschriebene Lieferungen an und reicht sie weiter) sowie `POST /api/yamtrack` (nur bei eingeschaltetem Helfer) und `POST /api/aufgaben` (eingesprochene Aufgaben und Einkäufe), beide nur mit dem Schlüssel des verbundenen Notiz-Assistenten – diese Liste nicht erweitern.
