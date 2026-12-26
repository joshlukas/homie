#!/usr/bin/env bash
# Prüft vor einem Commit oder Push, dass nichts Privates im Repository steht:
# Heimnetz-Adressen, Schlüssel/Tokens und eigene Wörter (Namen, Domains).
#
#   scripts/privat-pruefung.sh [WOERTERDATEI]          # vor jedem Commit
#   scripts/privat-pruefung.sh --push WOERTERDATEI     # vor jedem Push, Wörterdatei ist Pflicht
#   scripts/privat-pruefung.sh --hook WOERTERDATEI     # wie --push, für .git/hooks/pre-push: liest auf der Eingabe, was hochgeladen wird
#
# Die Wörterdatei (ein Wort oder regulärer Ausdruck je Zeile) liegt außerhalb des Repositorys. Geprüft werden alle
# Dateien samt Namen, die Git kennt oder aufnehmen würde, Texte und Beteiligte aller Commits, Zweige und Marken sowie der
# Inhalt aller Commits, die noch auf keinem Server liegen – auch das, was ein späterer Commit wieder entfernt hat.
#
# In Bilder und andere Binärdateien kann das Skript nicht hineinsehen. Mit --push hält es bei neuen an, bis du sie
# angesehen und ihre Kennung in WOERTERDATEI.gesehen eingetragen hast (eine je Zeile).
#
# Ende mit 0 = bestanden, 1 = etwas gefunden, 2 = Prüfung nicht möglich.
set -uo pipefail
push=0; hook=0
case "${1:-}" in --push) push=1; shift;; --hook) push=1; hook=1; shift;; esac
liste="${1:-}"
[ -n "$liste" ] && liste=$(realpath -m -- "$liste")
cd "$(git rev-parse --show-toplevel)" || exit 2
git() { command git -c core.quotePath=false "$@"; }

woerter=""
if [ -n "$liste" ]; then
  if [ ! -f "$liste" ] || [ ! -r "$liste" ]; then echo "✗ Die Wörterdatei fehlt oder ist nicht lesbar. Nichts geprüft."; exit 2; fi
  # auch mit Windows-Zeilenenden oder BOM gespeichert
  woerter=$(sed -e '1s/^\xEF\xBB\xBF//' -e 's/\r$//' "$liste" | grep -v '^[[:space:]]*$' | paste -sd'|')
  if [ -z "$woerter" ]; then echo "✗ Die Wörterdatei ist leer. Nichts geprüft."; exit 2; fi
  echo | grep -iE -e "($woerter)" >/dev/null 2>&1
  if [ $? -gt 1 ]; then echo "✗ Die Wörterdatei enthält einen ungültigen Ausdruck. Nichts geprüft."; exit 2; fi
elif [ $push -eq 1 ]; then
  echo "✗ Vor einem Push ist die Wörterdatei Pflicht: scripts/privat-pruefung.sh --push WOERTERDATEI"; exit 2
fi

T=$(mktemp -d) || exit 2
trap 'rm -rf "$T"' EXIT
: > "$T/zeilen"; : > "$T/binaer"; : > "$T/refs"

# Was genau hochgeladen wird, weiß nur der Hook – etwa bei „git push origin <commit>:refs/heads/neu“.
dazu=()
if [ $hook -eq 1 ]; then
  while read -r lokal sha fern _; do
    echo "Ziel: $lokal $fern" >> "$T/refs"
    [ -n "${sha//0/}" ] && dazu+=("$sha")
  done
fi
git rev-list --branches --tags HEAD ${dazu[@]+"${dazu[@]}"} --not --remotes > "$T/neu" || exit 2
git for-each-ref --format='Zweig oder Marke: %(refname:short) %(taggername) %(taggeremail) %(if)%(taggername)%(then)%(contents)%(end)' refs/heads refs/tags >> "$T/refs" || exit 2

gleich() { git rev-parse -q --verify "$1" 2>/dev/null; }
while read -r c; do
  k="Commit ${c:0:7}"
  # -m zeigt auch, was erst beim Zusammenführen entstand; --no-renames, damit Umbenanntes ganz erscheint
  git show -m --no-renames --no-color --no-ext-diff --no-textconv --format= "$c" -- . ':!scripts/privat-pruefung.sh' > "$T/diff" || exit 2
  grep -a '^+' "$T/diff" | sed "s/^/Inhalt von $k: /" >> "$T/zeilen"
  git show -m --no-renames --name-only --format= -z "$c" > "$T/namen" || exit 2
  tr '\n\0' ' \n' < "$T/namen" | sed "s/^/Dateiname in $k: /" >> "$T/zeilen"
  git show -m --no-renames --numstat --format= -z "$c" > "$T/zahlen" || exit 2
  while IFS= read -r -d '' z; do
    case "$z" in *$'-\t-\t'*) d="${z#*$'-\t-\t'}"
      if gleich "$c:$d" >/dev/null; then echo "$(gleich "$c:$d") ${d//$'\n'/ }" >> "$T/binaer"
      elif gleich "$c^:$d" >/dev/null || [ -n "$(git rev-list --parents -n1 "$c" | cut -d' ' -f3-)" ]; then :      # hier nur entfernt
      else echo "unklar ${d//$'\n'/ }" >> "$T/binaer"; fi;; esac
  done < "$T/zahlen"
done < "$T/neu"
git ls-files -co --exclude-standard -z > "$T/dateien" || exit 2
git log --all --format='Commit %h: %an <%ae> / %cn <%ce> %s %b' > "$T/log" 2>/dev/null
for c in ${dazu[@]+"${dazu[@]}"}; do git log -1 --format='Commit %h: %an <%ae> / %cn <%ce> %s %b' "$c" >> "$T/log" 2>/dev/null; done
while read -r c; do git log -1 --format='Commit %h: %an <%ae> / %cn <%ce> %s %b' "$c"; done < "$T/neu" >> "$T/log"

fund=0
suche() { # $1 = Beschreibung, $2 = Muster (erweiterter regulärer Ausdruck), $3 = grep-Zusatz
  local treffer
  treffer=$( { xargs -0 -r grep -nIE ${3:-} -e "$2" -- < "$T/dateien" 2>/dev/null; \
               tr '\n\0' ' \n' < "$T/dateien" | grep -aE ${3:-} -e "$2" | sed 's/^/Dateiname: /'; \
               grep -haE ${3:-} -e "$2" "$T/log" "$T/refs" "$T/zeilen"; } \
             | grep -av -e '^scripts/privat-pruefung.sh:' | sed 's/<noreply@anthropic\.com>//g' | grep -aE ${3:-} -e "$2" | sort -u )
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
binaer_hier() { [ -f "$1" ] && [ -s "$1" ] && ! grep -qI '' "$1" && echo "$(git hash-object -- "$1") ${1//$'\n'/ }" >> "$T/binaer"; }
while IFS= read -r -d '' d; do binaer_hier "$d"; done < <(git ls-files -o --exclude-standard -z)
while IFS= read -r -d '' d; do binaer_hier "$d"; done < <(git diff --name-only --no-renames -z HEAD 2>/dev/null)
if [ -n "$liste" ] && [ -r "$liste.gesehen" ]; then
  grep -oE '^[0-9a-f]{40}' "$liste.gesehen" > "$T/gesehen"; echo "keine-kennung" >> "$T/gesehen"
  binaer=$(sort -u "$T/binaer" | grep -v -F -f "$T/gesehen")
else binaer=$(sort -u "$T/binaer"); fi
if [ -n "$binaer" ]; then
  echo "! Bilder und andere Binärdateien, von Hand ansehen (auch Metadaten):"; echo "$binaer" | sed 's/^/    /'
  [ $push -eq 1 ] && fund=1
fi

[ $fund -eq 0 ] && echo "Bestanden." || echo "Bitte prüfen, bevor etwas hochgeladen wird."
exit $fund
