# Homie

**Ein Dashboard fürs Heimnetz, das sich selbst aufbaut.** Du startest ein fertiges Image, legst ein Passwort an und gehst durch das Onboarding: Homie erkundet dein Heimnetz (nur lesend), zeigt gefundene Dienste als Karten, und sobald du einen Dienst verbindest, schaltet sich das passende Modul ein. Alles läuft bei dir zu Hause; Homie liest die verbundenen Dienste und speichert deren Inhalte nicht.

![Heute: Kontingent, nächste Termine, eine Entscheidung](docs/bilder/mein-tag.webp)

▶ [Video: Rundgang in zwei Minuten](docs/homie-rundgang.mp4) – zeigt, was Homie macht. Es stammt aus einer früheren Fassung: Menü, Farben und die Seite *Dokumente* sehen heute anders aus, wie auf den Bildern hier.

> Alle Bilder und das Video stammen aus der mitgelieferten Demo mit **erfundenen Daten** (`python scripts/demo.py`). Namen, Beträge, Dokumente und Geräte sind ausgedacht.

## Was du damit machst

| | |
|---|---|
| **Heute** – eine Bildschirmseite: was bis Monatsende noch frei ist (und wie viel pro Tag), die nächsten drei Termine, eine Entscheidung nach der anderen und der Stand beim Training. Dazu eine Zeile zum Server: Sie meldet nur Störungen (Dienst antwortet nicht, Maschine aus, Container abgestürzt, Speicher voll oder fehlerhaft, Sicherung fehlgeschlagen). Warnungen erscheinen nur, wenn etwas Aufmerksamkeit braucht. | ![Heute](docs/bilder/mein-tag.webp) |
| **Trainingskalender** – jede Woche zählt von Montag bis Sonntag gegen dein Ziel; dazu Monate und Jahre im Vergleich. | ![Trainingskalender](docs/bilder/mein-tag-koerper.webp) |
| **Neu** – der Plus-Knopf auf jeder Seite: etwas im Eingang ablegen, sprechen, das Gedächtnis fragen. In den **Eingang** kommen Texte, Links, Fotos und beliebige Dateien – getippt, eingefügt, auf die Seite gezogen oder am Android-Handy über „Teilen“ (dafür Homie über https öffnen und installieren). Das Original bleibt unverändert; auf Wunsch wertet der Notiz-Assistent eine Kopie als Notiz oder Beleg aus. Ohne Heimnetz wartet alles auf dem Gerät, bis Homie wieder offen ist. Eine Aufnahme, die nicht gleich ankommt, bleibt im Gerät und wird nachgesendet. | ![Aufnahme](docs/bilder/aufnahme.webp) |
| **Gedächtnis** – eine Frage stellen, die Antwort kommt aus deinen Notizen, Dokumenten und dem Profil, mit Fundstellen. Beantwortet wird im Heimnetz; an eine KI außerhalb geht eine Frage nur, wenn du den Knopf dafür drückst. Unter *Notizen* steht alles Eingesprochene nach Tagen. | ![Notizen](docs/bilder/gedaechtnis.webp) |
| **Dokumente** – dein Paperless-ngx-Archiv als Stream: ein Dokument je Bildschirm, so groß und scharf wie der Bildschirm es zulässt. Suche im Volltext, Angaben und Filter stehen daneben, eine Zeitachse führt durch die Jahre, der Leser zeigt das ganze PDF. | ![Dokumente als Stream](docs/bilder/dokumente.webp) |
| **Geld** – vom Kontostand aus gerechnet: Girokonto − Kreditkarte − was noch weggeht + was noch reinkommt = frei bis Monatsende. Posten, Buchungen, Ausgaben nach Art und Geteiltes klappen auf. | ![Geld](docs/bilder/finanzen.webp) |
| **Gesundheit** – Schritte, Puls, Schlaf und mehr aus der Home-Assistant-App des Handys, mit Wochenverlauf. | ![Gesundheit](docs/bilder/gesundheit.webp) |
| **Blueprint** – dein Heimnetz an einem Ort: ein eigener, handgeschriebener Plan, dessen Abschnitte selbst zu Bereichen werden, der Zustand aller *Dienste*, das *Netz* mit Geräten, VMs und Containern, und der *Assistent*. | ![Blueprint: Dienste](docs/bilder/blueprint-dienste.webp) |
| **Onboarding** – hier lernt Homie dein Heimnetz kennen: erkunden, Dienst verbinden, Modul erscheint. | ![Onboarding](docs/bilder/onboarding.webp) |

Am Handy sieht es so aus:

<p>
<img src="docs/bilder/handy-aufnahme.webp" width="30%" alt="Aufnahme am Handy">
<img src="docs/bilder/handy-mein-tag.webp" width="30%" alt="Heute am Handy">
<img src="docs/bilder/handy-dokumente.webp" width="30%" alt="Dokumente am Handy">
</p>

## So läuft es ab

### Vom Start bis zum fertigen Dashboard

```mermaid
flowchart LR
    A["Stack anlegen<br>(Portainer oder docker compose)"] --> B["Homie öffnen,<br>Passwort anlegen"]
    B --> C["Onboarding:<br>Heimnetz erkunden"]
    C --> D["Gefundene Dienste<br>erscheinen als Karten"]
    D --> E["Dienst verbinden:<br>Schlüssel eintragen,<br>Homie prüft ihn"]
    E --> F["Passendes Modul<br>schaltet sich ein"]
    F --> D
```

Kein Dienst, kein Modul: Homie zeigt nur, was bei dir wirklich vorhanden und verbunden ist. Schlüssel liegen verschlüsselt im Datenordner der Installation, nie im Programm.

### Vom gesprochenen Satz zum Eintrag

```mermaid
flowchart LR
    U["Du sprichst eine Notiz ein<br>oder fotografierst einen Beleg"] --> H["Homie<br>(Plus-Knopf)"]
    H -->|reicht nur weiter| N["Notiz-Assistent<br>im Heimnetz"]
    N --> K["Lokale KI:<br>mitschreiben, Foto lesen,<br>einordnen"]
    K --> G["Einkauf → geteilte<br>Haushaltskasse"]
    K --> Y["Serie oder Film →<br>Serien-Verwaltung"]
    K --> T["Training →<br>Trainingskalender"]
    K --> M["Aufgabe, Termin,<br>Notiz, Frage"]
    G --> MT["Notizen und Heute"]
    Y --> MT
    T --> MT
    M --> MT
```

Ein Beispiel: „Beim Bäcker zwei Brötchen für 4,30“ wird ein Eintrag unter *Essen und Trinken* und – wenn du eine geteilte Haushaltskasse führst – eine Ausgabe dort. „Gestern zwei Folgen von … geschaut“ landet mit dem richtigen Tag in der Serien-Verwaltung. Ein fotografierter Kassenbon wird gelesen und genauso eingeordnet.

### Wer mit wem spricht

```mermaid
flowchart TB
    subgraph Heimnetz
        B["Browser / Handy"] -->|Anmeldung mit Passwort| HO["Homie"]
        HO -->|liest| HA["Home Assistant<br>Kalender, Gesundheitswerte"]
        HO -->|liest| PL["Paperless-ngx<br>Dokumente"]
        HO -->|liest, reicht Aufnahmen weiter| NA["Notiz-Assistent<br>Sprachnotizen, Finanzen"]
        HO -->|liest| PX["Proxmox<br>VMs und Container"]
        HO -.->|nur lesend, über Zwischendienst| DO["Docker auf dem Rechner"]
        NA -->|trägt Gesehenes ein| HO
        HO -.->|freiwilliger Helfer| YT["Yamtrack"]
    end
    Internet["Internet"] x--x HO
```

Homie ist für das Heimnetz gedacht. **Bitte nicht ins Internet freigeben.**

## Was du brauchst – und was nicht dabei ist

- Einen Linux-Rechner mit Docker (Mini-PC, VM, NAS). Mehr braucht Homie selbst nicht.
- Module erscheinen nur für Dienste, die du schon betreibst: **Home Assistant** (Heute, Einkaufsliste, Gesundheit), **Paperless-ngx** (Dokumente), **Proxmox** (Netzplan mit VMs).
- *Aufnahme*, *Geld* und die eingesprochenen *Notizen* setzen einen eigenen Dienst voraus, den **Notiz-Assistenten**: Er verschriftlicht Sprachnotizen mit lokaler KI, liest Fotos, wertet Kontoauszüge aus und trägt in andere Dienste ein. **Dieser Dienst gehört nicht zu diesem Repository.** Homie spricht mit ihm über eine kleine Schnittstelle (`/api/eintraege`, `/api/finanzen`, `/api/aufnahme` …); wer sie nachbaut, kann die Module nutzen. *Gedächtnis* braucht zusätzlich dessen Gedächtnis-Dienst (`/api/frage`, `/api/stand`; Homie sucht ihn auf demselben Rechner unter Port 8097, anders mit `HOMIE_GEDAECHTNIS_URL`). Wie die Antworten aussehen, zeigt [scripts/demo.py](scripts/demo.py).
- Die *Aufgaben* auf „Heute“ kommen aus einer Aufgabenliste in Home Assistant: `todo.aufgaben` (Integration „Lokale To-do-Liste“, Name „Aufgaben“) oder eine andere, genannt in `HOMIE_AUFGABEN_LISTE`. Homie hakt dort ab und trägt Neues ein; das hinterlegte Home-Assistant-Konto muss die Liste also benutzen dürfen (ein gewöhnliches Konto ohne Verwalterrechte genügt). Verworfene Aufgaben werden nicht gelöscht, sondern als erledigt mit Vermerk abgelegt.
- Die *Einkaufsliste* ist ebenfalls eine Liste in Home Assistant: `todo.einkaufsliste` (Integration „Einkaufsliste“) oder eine andere, genannt in `HOMIE_EINKAUF_LISTE` (leer = aus). Homie trägt ein, hakt ab, holt zurück und benennt um, gelöscht wird nichts. Über https öffnet sich die Seite auch ohne Empfang; Häkchen merkt sich dann das Gerät und trägt sie nach, sobald die Seite wieder Verbindung hat. Mit Notiz-Assistent lässt sich ein Zettel fotografieren (`/api/einkauf/foto`); eingetragen wird erst nach dem Durchsehen.
- Alle Module lesen nur und speichern keine Inhalte. Eingesprochene und getippte Aufgaben hält Homie fest, bis sie in der Liste von Home Assistant stehen; danach bleibt nur ein Prüfwert. Weitere Ausnahmen, jeweils nur auf deinen Klick: Der Eingang bewahrt auf, was du ablegst (unverschlüsselt, also nichts für Passwörter). Eine Aufnahme, eine Kopie aus dem Eingang oder ein Kontoauszug wird an den Notiz-Assistenten abgegeben, eine Frage ans Gedächtnis gestellt, und wenn du einen seiner Vorschläge annimmst oder ablehnst, gibt Homie diese Entscheidung weiter. Der Aufnahmeknopf braucht eine https-Adresse, weil Browser das Mikrofon sonst nicht freigeben.

## Erst ansehen, dann installieren

```bash
pip install -r requirements.txt
python scripts/demo.py        # → http://127.0.0.1:8095, Passwort steht in der Ausgabe
```

Die Demo startet Homie mit erfundenen Daten und nachgestellten Diensten, nur auf deinem Rechner.

## Installation in drei Schritten

Du brauchst einen Linux-Rechner mit Docker (ein Mini-PC, eine VM, ein NAS). Homie kommt als fertiges, öffentliches Image – gebaut werden muss nichts, und ein Token braucht es dafür nicht.

### Weg A: mit Portainer

1. **Stack anlegen:** Portainer → *Stacks* → *Add stack* → *Web editor*, Name `homie`. Den Inhalt von [docker-compose.yml](docker-compose.yml) hineinkopieren.
2. **Starten:** *Deploy the stack*. Portainer lädt das Image und startet Homie.
3. **Öffnen:** `http://<Adresse-des-Rechners>:8090` im Browser aufrufen und dein Passwort anlegen. Alles Weitere geschieht im Tab *Onboarding*.

### Weg B: ohne Portainer

1. **Holen:** `docker-compose.yml` in einen leeren Ordner auf dem Rechner legen.
2. **Starten:** in diesem Ordner `docker compose up -d`
3. **Öffnen:** `http://<Adresse-des-Rechners>:8090` aufrufen und dein Passwort anlegen.

Lege das Passwort gleich nach dem Start an: Bis dahin könnte es jeder in deinem Heimnetz tun.

## Was öffentlich ist und was nicht

| | Sichtbarkeit | Inhalt |
|---|---|---|
| Image `ghcr.io/joshlukas/homie` | öffentlich | nur das Programm – keine Daten, keine Schlüssel, keine Adressen |
| Dieses Repository | öffentlich | Quelltext und seine Geschichte – nur Programm, Beispielkonfiguration und erfundene Demo-Daten |
| Datenordner der Installation | nur auf deinem Rechner | alles Persönliche |

**Woher kommt das Image?** GitHub baut es bei jeder Änderung automatisch aus diesem Quelltext ([.github/workflows/image.yml](.github/workflows/image.yml)). Vorher laufen die Tests und die Privat-Prüfung: Steht im Repository eine Heimnetz-Adresse, ein Schlüssel oder eine E-Mail-Adresse, wird nichts gebaut und nichts veröffentlicht.

**Stack direkt aus dem Repository (optional):** In Portainer geht statt *Web editor* auch *Repository* (`https://github.com/joshlukas/homie`). Mit `git clone` lässt sich Homie auch ohne das Image vor Ort bauen.

## Was wo liegt

| Ort | Inhalt |
|---|---|
| Dieses Repository | Nur Programm und Beispielkonfiguration. Nichts Persönliches. |
| Volume `homie-daten` (im Container `/data`) | Alles Private: dein Konto (Passwort nur als scrypt-Prüfwert), Sitzungen, gefundene Dienste, eingetragene Schlüssel (AES-256-GCM-verschlüsselt) und der Hauptschlüssel dazu. Im Ordner `eingang` die abgelegten Originale, unverschlüsselt. Größte Datei `HOMIE_EINGANG_MAX_MB` (500), frei bleiben `HOMIE_EINGANG_FREI_GB` (5). |
| Dein Gerät | Was du abgelegt hast, bis Homie es als gespeichert bestätigt. |

Eine Sicherung von Homie ist eine Sicherung dieses Volumes. Nur den Eingang, ohne Schlüssel und Konto, holt `scripts/eingang-sicherung.py` auf einen anderen Rechner und prüft dabei jede Datei; zurück geht es mit `python -m homie eingang-zurueckspielen`. Wer das Volume samt Hauptschlüssel-Datei kopiert, kann die Schlüssel lesen – wer das trennen will, setzt `HOMIE_MASTER_KEY` (siehe `.env.example`).

## Der Stack

- **homie** – das Dashboard. Läuft im Netz des Rechners (`network_mode: host`), damit die Erkundung Geräte im Heimnetz sehen kann. Ohne Root-Rechte, Dateisystem nur lesbar, schreibt ausschließlich in den Datenordner.
- **docker-lesen** – ein Zwischendienst, der Homie einen *nur lesenden* Blick auf Docker gibt (welche Container laufen). Homie bekommt den Docker-Zugang nie direkt, und der Zwischendienst ist nur auf dem Rechner selbst erreichbar. Abschalten mit `HOMIE_DOCKER_LESEN=0`.
- **bilder-freigabe** – freiwillig und von Haus aus abgeschaltet (`HOMIE_BILDER_FREIGABE=1` schaltet sie ein). Gibt den Bilder-Ordner für das Bild des Tages im Heimnetz frei (Samba, Port 445, ohne Passwort). Sieht nur diesen einen Ordner, läuft ohne Sonderrechte und wird beim ersten Start auf dem Rechner selbst aus dem offiziellen Alpine-Abbild gebaut.
- **yamtrack-helfer** – freiwillig und von Haus aus abgeschaltet (`HOMIE_YAMTRACK_SCHREIBEN=1` schaltet ihn ein). Trägt Gesehenes aus Sprachnotizen in ein Yamtrack ein, das auf demselben Rechner läuft. Dafür hat dieser eine Helfer den Docker-Zugang – wer den hat, könnte grundsätzlich alles auf dem Rechner. Deshalb ist er von Homie getrennt, nur auf dem Rechner selbst erreichbar, kennt genau zwei Aufträge (Titel suchen, Gesehenes eintragen) und führt nur sein festes Programm im Yamtrack-Container aus. Aufträge nimmt Homie nur vom verbundenen Notiz-Assistenten an (`POST /api/yamtrack`, mit dessen Schlüssel).

Einstellungen sind freiwillig; alle stehen mit Erklärung in [.env.example](.env.example). Auf Docker Desktop (Windows/Mac) funktioniert das Heimnetz des Rechners anders – vorgesehen ist ein Linux-Rechner.

## Die Erkundung

Ein Klick auf *Heimnetz erkunden* im Onboarding – nie von selbst. Homie liest dabei nur:

1. **Eigenes Netz bestimmen:** nur private Adressbereiche, höchstens 254 Adressen um die eigene.
2. **Ports prüfen:** bei jeder Adresse ein Verbindungsversuch auf rund zwei Dutzend bekannten Ports. Drucker- und SSH-Ports sind ausgenommen.
3. **Dienste erkennen:** offene Web-Ports werden einmal abgerufen; im Katalog ([homie/katalog.py](homie/katalog.py)) steht, woran ein Dienst zu erkennen ist. Weiterleitungen aus dem Heimnetz hinaus werden nicht verfolgt.
4. **Docker lesen:** welche Container auf diesem Rechner laufen, über den nur lesenden Zwischendienst.

Homie meldet sich dabei nirgends an und ändert nichts. Das Ergebnis liegt ausschließlich im Datenordner.

**Von Hand hinzufügen:** Dienste, die nur über einen Namen erreichbar sind (etwa hinter einem Proxy), findet die Suche nach Adressen nicht. Dafür gibt es im Onboarding ein Feld für die Adresse; Homie sieht dort nach, ob ein bekannter Dienst antwortet. Zusätzlich sieht die Erkundung sich alle Ports an, die Docker auf diesem Rechner veröffentlicht.

**Verbinden:** Auf der Karte eines Dienstes trägst du seinen Schlüssel ein. Homie prüft ihn mit einem einzigen lesenden Aufruf bei genau diesem Dienst und legt ihn erst dann verschlüsselt ab. *Trennen* löscht ihn wieder.

## Pläne und helfende Agenten

Ist Proxmox verbunden, zeigt der Netzplan auch die virtuellen Maschinen, und Homie kann **Pläne** für neue VMs aufschreiben: was angelegt würde, was dafür geladen wird und woher, und ob dein Rechner genug Arbeitsspeicher und Platz hat. Ein Plan ist ein Entwurf – angelegt wird nichts.

**Ausführen** kann Homie einen Plan nur, wenn drei Dinge zusammenkommen: der Plan ist machbar, das Proxmox-Token hat die nötigen Schreibrechte (mit einem nur lesenden Token gibt es den Knopf gar nicht; die Planseite nennt die fehlenden Rechte und die Befehle dafür), und du setzt im Dashboard den Haken und bestätigst. Dann legt Homie genau eine neue VM an, gibt ihr eine Einrichtungsanweisung mit (Benutzer ohne Passwort, nur Schlüssel; Docker) und schreibt jeden Schritt ins Protokoll. Bestehende VMs fasst Homie nicht an, und es löscht nie etwas – das steht so im Programm ([homie/ausfuehren.py](homie/ausfuehren.py)) und wird von den Tests überwacht. Empfohlen ist ein eigener Proxmox-Bereich („Pool“) `homie`: Dann *kann* das Token an bestehenden VMs auch gar nichts ändern.

Wer sich von einem KI-Agenten helfen lässt, erzeugt ihm im Onboarding einen eigenen Schlüssel. Damit kann der Agent den Stand lesen und Pläne vorschlagen; bestätigen, verbinden oder Schlüssel sehen kann er nicht. Einzelheiten in [AGENTS.md](AGENTS.md).

## Gesundheitsdaten vom Handy

Schickt eine Gesundheits-App auf dem Handy ihre Daten an `…/api/health-webhook`, reicht Homie sie unverändert an den Notiz-Assistenten weiter. Dieser Weg braucht weder Anmeldung noch einen Schlüssel von Homie: Die App unterschreibt ihre Lieferung, der Notiz-Assistent prüft die Unterschrift; Homie kennt das Geheimnis der App nicht und speichert nichts. Ohne Unterschrift, bei mehr als 12 MB, mehr als 30 Lieferungen je Minute oder mehr als zwei gleichzeitig vom selben Gerät lehnt Homie selbst ab.

## Fotos und Kontoauszüge

Fotos und Dateien kommen über den Plus-Knopf → *Ablegen* in den Eingang. Dort wählst du, was damit geschehen soll: nur ablegen, als Notiz einordnen, Beleg auswerten oder Kontoauszug einlesen. Bei Notiz und Beleg bekommt der Notiz-Assistent eine Kopie, das Original bleibt im Eingang. Ein Kontoauszug (Umsatz-Export der Bank als CSV oder Excel) geht dagegen nur an die Finanzauswertung, Homie behält ihn nicht; hochladen lässt er sich auch direkt auf der Seite *Geld*.

## Bild des Tages

„Heute“ zeigt oben ein Bild, jeden Tag ein anderes. Die Bilder (jpg, png, webp, gif, avif) liegen im Volume `homie-bilder`; Homie liest dort nur. Ist der Ordner leer, bleibt der Platz weg. Wiederholt wird ein Bild erst, wenn alle an der Reihe waren.

Läuft auf demselben Rechner Immich, fragt Homie dessen Gesichtserkennung, wo auf dem Bild Gesichter sind, und richtet den Ausschnitt danach aus. Das Bild bleibt dabei auf dem Rechner, gemerkt werden nur vier Zahlen je Bild. Ohne Immich oder ohne Gesicht gilt die Bildmitte; `HOMIE_BILD_GESICHTER=0` schaltet es ab. Fotos mit Drehvermerk (EXIF) bleiben außen vor.

Mit `HOMIE_BILDER_FREIGABE=1` gibt der kleine Dienst `bilder-freigabe` diesen einen Ordner im Heimnetz als Windows-Freigabe frei: `smb://<Rechner>/bilder`, zum Lesen und Schreiben. Die Freigabe hat **kein Passwort** – jedes Gerät im Heimnetz kann Bilder ablegen und löschen. Schalte sie nur ein, wenn du allen Geräten dort vertraust; angenommen werden ohnehin nur private Adressen. Ohne Freigabe kommen Bilder zum Beispiel mit `docker cp` in das Volume.

## Eigene Seiten

Liegt im Ordner `seiten` des Datenordners eine Datei `blueprint.html`, erscheint sie als Bereich *Plan* unter *Blueprint*: als Standbild ohne Skripte, mit Homies Menü dazu. Abschnitte der Form `<section id="keller" data-titel="Keller">` werden stattdessen selbst zu Bereichen im Menü; die Kennungen `dienste`, `netz` und `assistent` stehen dabei auf derselben Seite wie Homies eigene Angaben dazu. Weitere HTML-Dateien dort erscheinen als zusätzliche Punkte unter *Mehr*. Solche Seiten laufen abgeschottet: Skripte dürfen laufen, kommen aber nicht an Homies Anmeldung oder Schnittstellen und laden nichts aus dem Internet nach (außer Bildern).

## Module

Jedes Modul erklärt in [homie/module.py](homie/module.py), welchen Dienst und welchen Schlüssel es braucht. Es erscheint erst im Menü, wenn ein passender Dienst verbunden ist und sein Schlüssel in der Ablage liegt. Bis dahin steht im Onboarding, was noch fehlt.

## Alltag

- **Aktualisieren:** Portainer → Stack → *Pull and redeploy* (mit *Re-pull image*). Ohne Portainer: `docker compose pull && docker compose up -d`.
- **Dienst ohne Browser verbinden:** `docker exec -i homie python -m homie verbinden "Home Assistant" token < datei-mit-dem-token` – der Schlüssel kommt über die Eingabe, wird beim Dienst geprüft und verschlüsselt abgelegt; angezeigt wird er nie. Mit `--adresse URL` wird der Dienst vorher hinzugefügt.
- **Passwort vergessen:** `docker exec homie python -m homie passwort-zuruecksetzen` – danach legst du im Browser ein neues an. Daten und Schlüssel bleiben.
- **Auf eine von Homie angelegte VM kommen:** `docker exec homie python -m homie plan-schluessel NR` gibt den privaten SSH-Schlüssel zu Plan NR aus (Benutzer `homie`). Im Browser erscheint er nie. Behandle die Ausgabe wie ein Passwort.
- **Entfernen:** Stack löschen. Das Volume `homie-daten` bleibt, bis du es ausdrücklich löschst.

## Entwicklung

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v                 # Tests
HOMIE_DATA=./data HOMIE_DOCKER_LESEN=0 python -m homie  # lokal starten, http://localhost:8090
scripts/privat-pruefung.sh --push WOERTERDATEI          # vor jedem Push: nichts Privates im Repository?
```

Wer sich von einem KI-Agenten helfen lässt: [AGENTS.md](AGENTS.md).

## Lizenz

Homie steht unter der [MIT-Lizenz](LICENSE). Die mitgelieferte Schrift Inter steht unter der SIL Open Font License, siehe [homie/static/schrift/LIZENZ.txt](homie/static/schrift/LIZENZ.txt).
