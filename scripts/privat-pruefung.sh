#!/usr/bin/env bash
# Prüft vor einem Commit oder Push, dass nichts Privates im Repository steht:
# Heimnetz-Adressen, Schlüssel/Tokens und eigene Wörter (Namen, Domains).
#
#   scripts/privat-pruefung.sh [WOERTERDATEI]          # vor jedem Commit
#   scripts/privat-pruefung.sh --push WOERTERDATEI     # vor jedem Push, Wörterdatei ist Pflicht
#
# Die Wörterdatei (ein Wort oder regulärer Ausdruck je Zeile) liegt außerhalb des Repositorys. Geprüft werden alle
# Dateien, die Git kennt oder aufnehmen würde, die Texte aller Commits und der Inhalt aller Commits, die noch auf
# keinem Server liegen – auch das, was ein späterer Commit wieder entfernt hat.
#
# In Bilder und andere Binärdateien kann das Skript nicht hineinsehen. Mit --push hält es bei neuen an, bis du sie
# angesehen und ihre Kennung in WOERTERDATEI.gesehen eingetragen hast (eine je Zeile).
#
# Ende mit 0 = bestanden, 1 = etwas gefunden, 2 = Prüfung nicht möglich.
set -uo pipefail
push=0
if [ "${1:-}" = "--push" ]; then push=1; shift; fi
liste="${1:-}"
[ -n "$liste" ] && liste=$(realpath -m -- "$liste")
cd "$(git rev-parse --show-toplevel)" || exit 2

woerter=""
if [ -n "$liste" ]; then
  if [ ! -f "$liste" ] || [ ! -r "$liste" ]; then echo "✗ Die Wörterdatei fehlt oder ist nicht lesbar. Nichts geprüft."; exit 2; fi
  woerter=$(grep -v '^[[:space:]]*$' "$liste" | paste -sd'|')
  if [ -z "$woerter" ]; then echo "✗ Die Wörterdatei ist leer. Nichts geprüft."; exit 2; fi
  echo | grep -iE -e "($woerter)" >/dev/null 2>&1
  if [ $? -gt 1 ]; then echo "✗ Die Wörterdatei enthält einen ungültigen Ausdruck. Nichts geprüft."; exit 2; fi
elif [ $push -eq 1 ]; then
  echo "✗ Vor einem Push ist die Wörterdatei Pflicht: scripts/privat-pruefung.sh --push WOERTERDATEI"; exit 2
fi

neu=$(git rev-list --branches --tags HEAD --not --remotes) || exit 2
neue_zeilen=$(mktemp) || exit 2
trap 'rm -f "$neue_zeilen"' EXIT
if [ -n "$neu" ]; then
  # Hinzugefügte Zeilen; -m zeigt auch, was erst beim Zusammenführen entstand.
  while read -r c; do
    git show -m --no-color --no-ext-diff --no-textconv --format= "$c" -- . ':!scripts/privat-pruefung.sh' | grep -a '^+' | sed "s/^/Inhalt von Commit ${c:0:7}: /"
  done <<< "$neu" > "$neue_zeilen"
fi

fund=0
suche() { # $1 = Beschreibung, $2 = Muster (erweiterter regulärer Ausdruck), $3 = grep-Zusatz
  local treffer
  treffer=$( { git ls-files -co --exclude-standard -z | xargs -0 -r grep -nIE ${3:-} -e "$2" --; \
               git ls-files -co --exclude-standard | grep -E ${3:-} -e "$2" | sed 's/^/Dateiname: /'; \
               git log --all --format='Commit %h: %an <%ae> %s %b' 2>/dev/null | grep -E ${3:-} -e "$2"; \
               grep -aE ${3:-} -e "$2" "$neue_zeilen"; } \
             | grep -v -e '^scripts/privat-pruefung.sh:' -e '<noreply@anthropic.com>' )
  if [ -n "$treffer" ]; then echo "✗ $1:"; echo "$treffer" | cut -c1-300 | sed 's/^/    /'; fund=1; else echo "✓ $1: nichts"; fi
}

# 192.0.2.x ist der Dokumentationsbereich und ausdrücklich erlaubt.
suche "Heimnetz-Adressen" '(^|[^0-9.])(10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|192\.168\.[0-9]{1,3}\.[0-9]{1,3}|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3})([^0-9]|$)'
suche "Schlüssel und Tokens" '(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|xox[abp]-[A-Za-z0-9-]{10,})'
suche "Fest eingetragene Zugänge" '(passwor[dt]|token|secret|api[_-]?key)[A-Za-z_]*["'"'"']?[[:space:]]*[:=][[:space:]]*["'"'"'][^"'"'"'$ {<]{8,}["'"'"']' -i
suche "E-Mail-Adressen" '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.(com|de|net|org|space|io)\b'
if [ -n "$woerter" ]; then suche "Eigene Wörter" "($woerter)" -i
else echo "! Eigene Wörter: NICHT geprüft, keine Wörterdatei angegeben"; fi

# Neue Binärdateien: in noch nicht hochgeladenen Commits und alles, was im Ordner dazukommen würde
binaer=$( { if [ -n "$neu" ]; then
              while read -r c; do
                git -c core.quotePath=false show -m --numstat --no-renames --format= "$c" | awk -F'\t' '$1 == "-" {print $3}' | while read -r d; do
                  echo "$(git rev-parse -q --verify "$c:$d") $d"; done
              done <<< "$neu"
            fi
            { git -c core.quotePath=false diff --numstat --no-renames HEAD | awk -F'\t' '$1 == "-" {print $3}'
              git -c core.quotePath=false ls-files -o --exclude-standard | while read -r d; do [ -s "$d" ] && ! grep -qI '' "$d" && echo "$d"; done; } \
              | while read -r d; do [ -f "$d" ] && echo "$(git hash-object -- "$d") $d"; done
          } | grep -E '^[0-9a-f]{40}' | sort -u )
if [ -n "$binaer" ] && [ -n "$liste" ] && [ -r "$liste.gesehen" ]; then
  binaer=$(echo "$binaer" | grep -v -F -f <(grep -oE '^[0-9a-f]{40}' "$liste.gesehen"; echo "keine-kennung"))
fi
if [ -n "$binaer" ]; then
  echo "! Bilder und andere Binärdateien, von Hand ansehen (auch Metadaten):"; echo "$binaer" | sed 's/^/    /'
  [ $push -eq 1 ] && fund=1
fi

[ $fund -eq 0 ] && echo "Bestanden." || echo "Bitte prüfen, bevor etwas hochgeladen wird."
exit $fund
