"use strict";
// Einkaufsliste. Maßgeblich ist die Liste in Home Assistant (/api/einkauf). Jeder Fingertipp wird zuerst als Schritt auf diesem Gerät
// festgehalten und gilt sofort auf dem Bildschirm; übertragen wird er nebenher und bleibt gemerkt, bis Homie ihn bestätigt.
// Angezeigt wird immer: letzter Stand aus Home Assistant + alles, was noch nicht bestätigt ist.
(() => {
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const CSRF = $("#einkaufskript").dataset.csrf, LANG = 200;
const putzen = (s) => String(s ?? "").replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim();
const kuerzen = (s) => [...s].slice(0, LANG).join("");      // nach Zeichen, nicht mitten durch ein Emoji
const schluessel = (s) => putzen(s).toLowerCase().replace(/[.,;]+$/, "");
const kennung = () => [...crypto.getRandomValues(new Uint8Array(8))].map((b) => b.toString(16).padStart(2, "0")).join("");

// ---------- Merken auf dem Gerät ----------
const ohneSpeicher = {};                    // springt ein, wenn der Browser nichts speichern lässt
const lesen = (n, sonst) => { if (n in ohneSpeicher) return ohneSpeicher[n]; try { return JSON.parse(localStorage.getItem("homie-einkauf-" + n)) ?? sonst; } catch (_) { return sonst; } };
const merken = (n, w) => { try { localStorage.setItem("homie-einkauf-" + n, JSON.stringify(w)); delete ohneSpeicher[n]; } catch (_) { ohneSpeicher[n] = w; } };
const schritte = () => lesen("schritte", []);      // immer frisch lesen: Ein zweiter offener Tab schreibt vielleicht auch
let stand = lesen("stand", null);                  // {punkte, zeit}
let gehakt = lesen("gehakt", {});                  // wann hier abgehakt: steht bis zum nächsten Tag unter „Abgehakt“, danach unter „Früher gekauft“
for (const k in gehakt) if (Date.now() - gehakt[k] > 12 * 3600e3) delete gehakt[k];

// Was die gemerkten Schritte aus dem Stand machen – dieselben Regeln wie in einkauf.py
function anwenden(punkte, liste) {
  const P = punkte.map((p) => ({...p}));
  const eintragen = (text) => {
    const gleich = P.filter((p) => schluessel(p.text) === schluessel(text));
    if (gleich.some((p) => !p.erledigt)) return;
    if (gleich.length) Object.assign(gleich[gleich.length - 1], {erledigt: false, wartet: true});
    else P.push({id: "", text, erledigt: false, wartet: true});
  };
  for (const s of liste) {
    if (s.art === "neu") { eintragen(s.text); continue; }
    const gleich = P.filter((p) => schluessel(p.text) === schluessel(s.text));
    const p = P.find((x) => x.id && x.id === s.id) || gleich.find((x) => !x.erledigt) || gleich[gleich.length - 1];
    if (s.art === "haken") { if (p) { if (p.erledigt !== s.erledigt && (s.erledigt || !P.some((x) => x !== p && !x.erledigt && schluessel(x.text) === schluessel(p.text)))) Object.assign(p, {erledigt: s.erledigt, wartet: true}); } else if (!s.erledigt) eintragen(s.text); }
    else if (p) Object.assign(p, P.some((x) => x !== p && !x.erledigt && schluessel(x.text) === schluessel(s.neu)) ? {erledigt: true, wartet: true} : {text: s.neu, wartet: true});
    else eintragen(s.neu);
  }
  return P;
}
const jetzt = () => anwenden(stand ? stand.punkte : [], schritte());

function tun(neue) {
  merken("schritte", [...schritte(), ...neue.map((s) => ({nr: kennung(), id: "", ...s}))]);
  zeichnen(); abgleich();
}

// ---------- Übertragen ----------
let laeuft = false, nochmal = false, stueck = 50, stoerung = "", hinweisUhr = 0;
function hinweis(text) { const h = $("#hinweis"); h.textContent = text; h.hidden = !text; clearTimeout(hinweisUhr); if (text) hinweisUhr = setTimeout(() => { h.hidden = true; }, 9000); }

async function abgleich() {
  if (laeuft) { nochmal = true; return; }
  laeuft = true;
  try {
    do {
      nochmal = false;
      const s = schritte().slice(0, stueck);
      let r, j = null;
      try {
        r = await fetch("/api/einkauf", s.length
          ? {method: "POST", headers: {"Content-Type": "application/json", "X-Homie-CSRF": CSRF}, body: JSON.stringify({schritte: s}), signal: AbortSignal.timeout(25000)}
          : {cache: "no-store", signal: AbortSignal.timeout(10000)});
      } catch (_) { stoerung = "netz"; break; }
      if (r.status === 401 || r.redirected) { stoerung = "anmeldung"; break; }
      if (r.status === 403) { stoerung = "neuladen"; break; }
      try { j = await r.json(); } catch (_) { /* Antwort vom Proxy, nicht von Homie */ }
      if (!j) { stoerung = "netz"; break; }
      if (s.length && r.status === 400) {          // darf nicht vorkommen; ein einzelner ungültiger Schritt soll aber nie alle anderen aufhalten
        if (s.length > 1) { stueck = 1; nochmal = true; continue; }
        entfernen(s); hinweis(`„${s[0].neu || s[0].text}“ ließ sich nicht eintragen.`); nochmal = true; continue;
      }
      if (s.length ? !j.ok : j.stand !== "da") { stoerung = j.fehler || j.grund || "Homie antwortet mit Fehler " + r.status; break; }
      if (s.length) {
        const zeile = [];
        entfernen(s);
        if (j.schon.length) zeile.push(j.schon.map((t) => `„${t}“`).join(", ") + (j.schon.length > 1 ? " stehen" : " steht") + " schon auf der Liste.");
        for (const a of j.aehnlich.slice(0, 3)) zeile.push(`„${a.text}“ ist eingetragen, „${a.vorhanden}“ steht auch schon da.`);
        if (j.abgelehnt.length) zeile.push("Home Assistant hat nicht angenommen: " + j.abgelehnt.join(", ") + ".");
        if (zeile.length) hinweis(zeile.join(" "));
        if (schritte().length) nochmal = true; else stueck = 50;
      }
      stand = {punkte: j.punkte, zeit: Date.now()}; merken("stand", stand); stoerung = "";
      zeichnen();
    } while (nochmal);
  } finally { laeuft = false; }
  zeichnen();
}
function entfernen(s) { const weg = new Set(s.map((x) => x.nr)); merken("schritte", schritte().filter((x) => !weg.has(x.nr))); }

// ---------- Zeichnen ----------
const halten = new Map();                   // eben angetippt: bleibt kurz an seinem Platz, sonst rückt die nächste Zeile unter den Finger
let ruhe = 0, bearbeitet = null, gedrueckt = false, offenesBild = false;
const teilVon = (p) => !p.erledigt ? "offen" : gehakt[schluessel(p.text)] ? "wagen" : "frueher";
const STIFT = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20l1-4L16.5 4.5l3 3L8 19z"/></svg>';
const zeile = (p, stift) => `<li><button type="button" class="punkt" role="checkbox" aria-checked="${p.erledigt}" data-id="${esc(p.id)}" data-text="${esc(p.text)}"><i></i><span>${esc(p.text)}${p.wartet && stoerung ? "<small>noch nicht übertragen</small>" : ""}</span></button>`
  + (stift ? `<button type="button" class="stift" data-id="${esc(p.id)}" data-text="${esc(p.text)}" aria-label="${esc(p.text)} ändern">${STIFT}</button>` : "") + "</li>";

function zeichnen() {
  lageZeigen();
  if (bearbeitet) return;                    // eine offene Eingabe nicht wegzeichnen; danach wird nachgeholt
  if (gedrueckt) { offenesBild = true; return; }      // Zeile nicht zwischen Drücken und Loslassen austauschen, sonst geht der Klick verloren
  const P = jetzt(), teile = {offen: [], wagen: [], frueher: []}, aktiv = document.activeElement, war = aktiv && aktiv.dataset && aktiv.dataset.text !== undefined ? [aktiv.className, aktiv.dataset.text] : null;
  for (const p of P) teile[halten.get(schluessel(p.text)) || teilVon(p)].push(p);
  teile.frueher.sort((a, b) => a.text.localeCompare(b.text, "de"));
  const n = P.filter((p) => !p.erledigt).length;
  $(".kopf h1").innerHTML = "Einkaufsliste" + (n ? ` <em>${n}</em>` : "");
  $("#offen").innerHTML = teile.offen.map((p) => zeile(p, true)).join("");
  $("#offen").hidden = !teile.offen.length;
  $("#leer").hidden = !!teile.offen.length || !stand;
  $("#wagen").innerHTML = teile.wagen.map((p) => zeile(p)).join("");
  $("#wagenteil").hidden = !teile.wagen.length;
  $("#frueher").innerHTML = teile.frueher.map((p) => zeile(p)).join("");
  $("#frueherteil").hidden = !teile.frueher.length;
  $("#frueherteil summary").textContent = `Früher gekauft (${teile.frueher.length})`;
  if (war) { const w = [...document.getElementsByClassName(war[0])].find((x) => x.dataset.text === war[1]); if (w) w.focus({preventScroll: true}); }
}
function lageZeigen() {
  const n = schritte().length, l = $("#lage");
  const rest = n ? ` ${n === 1 ? "Eine Änderung ist" : n + " Änderungen sind"} auf diesem Gerät gemerkt und ${n === 1 ? "wird" : "werden"} nachgetragen.` : "";
  l.hidden = !stoerung;
  if (stoerung === "netz") l.textContent = "Keine Verbindung zu Homie." + (rest || (stand ? ` Stand von ${new Date(stand.zeit).toLocaleString("de-DE", {weekday: "short", hour: "2-digit", minute: "2-digit"})} Uhr.` : ""));
  else if (stoerung === "anmeldung") l.innerHTML = `Die Anmeldung ist abgelaufen. <a href="/login">Neu anmelden</a>${esc(rest)}`;
  else if (stoerung === "neuladen") l.innerHTML = `Bitte die <a href="/m/einkauf">Seite neu laden</a>.${esc(rest)}`;
  else l.textContent = stoerung + rest;
}

// ---------- Antippen ----------
document.addEventListener("pointerdown", () => { gedrueckt = true; });
for (const e of ["pointerup", "pointercancel"]) document.addEventListener(e, () => setTimeout(() => { gedrueckt = false; if (offenesBild) { offenesBild = false; zeichnen(); } }, 40));
document.addEventListener("click", (ev) => {
  const b = ev.target.closest(".punkt, .stift");
  if (!b) return;
  const id = b.dataset.id, text = b.dataset.text, p = jetzt().find((x) => (id ? x.id === id : schluessel(x.text) === schluessel(text)));
  if (!p) return;
  if (b.classList.contains("stift")) { aendern(b.closest("li"), p); return; }
  const k = schluessel(p.text);
  if (!halten.has(k)) halten.set(k, teilVon(p));
  clearTimeout(ruhe); ruhe = setTimeout(() => { halten.clear(); zeichnen(); }, 1400);
  if (p.erledigt) delete gehakt[k]; else gehakt[k] = Date.now();
  merken("gehakt", gehakt);
  tun([{art: "haken", id: p.id, text: p.text, erledigt: !p.erledigt}]);
});
function aendern(li, p) {
  if (bearbeitet) return;
  bearbeitet = p;
  li.innerHTML = `<form class="aendern"><input type="text" maxlength="${LANG}" aria-label="Eintrag ändern" enterkeyhint="done"><button type="submit">Fertig</button></form>`;
  const f = li.firstChild, feld = f.firstChild;
  const zu = (speichern) => {
    if (bearbeitet !== p) return;
    bearbeitet = null;
    const neu = putzen(feld.value);
    if (speichern && neu && neu !== p.text) tun([{art: "aendern", id: p.id, text: p.text, neu}]); else zeichnen();
  };
  feld.value = p.text; feld.focus();
  f.addEventListener("submit", (e) => { e.preventDefault(); zu(true); });
  feld.addEventListener("keydown", (e) => { if (e.key === "Escape") zu(false); });
  f.addEventListener("focusout", (e) => { if (!f.contains(e.relatedTarget)) setTimeout(() => zu(true), 0); });
}

// ---------- Eintragen ----------
// Zeilen, Kommas und Strichpunkte trennen; ein Komma zwischen zwei Ziffern gehört zur Zahl („1,5 l“). Aufzählungszeichen fallen weg.
function aufteilen(text) {
  return text.split(/\r?\n|;|,(?!\d)|(?<!\d),/).map((t) => putzen(putzen(t).replace(/^(?:[-–—•*·]\s*(?:\[[ xX]?\]\s*)?|\[[ xX]?\]\s*|\d{1,2}[.)]\s+)/, ""))).map(kuerzen).filter(Boolean);
}
const feld = $("#dazutext"), passen = () => { feld.style.height = "50px"; if (feld.scrollHeight > 52) feld.style.height = feld.scrollHeight + 2 + "px"; };
feld.addEventListener("input", passen);
feld.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#dazu").requestSubmit(); } });
$("#dazu").addEventListener("submit", (e) => {
  e.preventDefault();
  const neue = aufteilen(feld.value);
  feld.value = ""; passen(); feld.focus();
  if (neue.length) { hinweis(""); tun(neue.map((text) => ({art: "neu", text}))); }
});

// ---------- Foto vom Zettel ----------
const zettel = $("#zettel"), knopf = $("#foto"), datei = $("#fotodatei");
// Verkleinern spart im Mobilfunk Zeit, und der Browser dreht das Bild dabei richtig herum. Kann er es nicht lesen, geht das Original.
async function verkleinern(f) {
  try {
    const b = await createImageBitmap(f), m = Math.min(1, 2000 / Math.max(b.width, b.height)), c = document.createElement("canvas");
    c.width = Math.round(b.width * m); c.height = Math.round(b.height * m);
    c.getContext("2d").drawImage(b, 0, 0, c.width, c.height);
    return await new Promise((j) => c.toBlob((x) => j(x || f), "image/jpeg", 0.88));
  } catch (_) { return f; }
}
function zettelZeile(text) {
  const li = document.createElement("li");
  li.innerHTML = `<input type="text" maxlength="${LANG}" aria-label="Eintrag" enterkeyhint="next"><button type="button" aria-label="Eintrag weglassen">×</button><small hidden>steht schon auf der Liste</small>`;
  const f = li.firstChild, da = () => { li.lastChild.hidden = !jetzt().some((p) => !p.erledigt && schluessel(p.text) === schluessel(f.value)); };
  f.value = text; da(); f.addEventListener("input", da);
  f.addEventListener("keydown", (e) => {     // die Eingabetaste führt zur nächsten Zeile; eingetragen wird nur mit dem Knopf
    if (e.key !== "Enter") return;
    e.preventDefault();
    const n = li.nextElementSibling; if (n) n.firstChild.focus(); else f.blur();
  });
  li.children[1].addEventListener("click", () => { li.remove(); if (!$("#zettelliste").children.length) zettel.hidden = true; });
  return li;
}
if (knopf) {
  knopf.addEventListener("click", () => datei.click());
  datei.addEventListener("change", async () => {
    const f = datei.files[0];
    datei.value = "";
    if (!f) return;
    knopf.disabled = true; clearTimeout(hinweisUhr); $("#hinweis").hidden = false; $("#hinweis").textContent = "Der Zettel wird gelesen …";
    try {
      const bild = await verkleinern(f);
      const r = await fetch("/api/einkauf/foto", {method: "POST", headers: {"Content-Type": bild.type || "image/jpeg", "X-Homie-CSRF": CSRF}, body: bild, signal: AbortSignal.timeout(70000)}).catch(() => null);
      if (r && (r.status === 401 || r.status === 403)) throw new Error("Bitte die Seite neu laden.");
      const j = r && await r.json().catch(() => null);
      if (!j) throw new Error("Keine Verbindung zu Homie. Bitte später noch einmal fotografieren.");
      if (!j.ok) throw new Error(j.fehler);
      if (!j.eintraege.length) throw new Error("Auf dem Foto war kein Einkaufszettel zu erkennen.");
      $("#zettelliste").append(...j.eintraege.map(zettelZeile));      // ein zweites Foto kommt dazu, bis alles eingetragen ist
      zettel.hidden = false; hinweis(""); zettel.scrollIntoView({block: "start"});
    } catch (e) { hinweis(e.message); }
    knopf.disabled = false;
  });
}
$("#zettelweg").addEventListener("click", () => { $("#zettelliste").textContent = ""; zettel.hidden = true; });
zettel.addEventListener("submit", (e) => {
  e.preventDefault();
  const neue = [...zettel.querySelectorAll("input")].map((i) => putzen(i.value)).filter(Boolean);
  $("#zettelliste").textContent = ""; zettel.hidden = true;
  if (neue.length) tun(neue.map((text) => ({art: "neu", text})));
});

// ---------- Los ----------
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/static/einkauf-sw.js", {scope: "/"}).catch(() => {});
zeichnen(); abgleich();
const wach = () => { if (document.visibilityState === "visible") abgleich(); };
setInterval(wach, 20000);
document.addEventListener("visibilitychange", wach);
addEventListener("online", wach);
addEventListener("storage", (e) => { if ((e.key || "").startsWith("homie-einkauf-")) { stand = lesen("stand", stand); gehakt = lesen("gehakt", gehakt); zeichnen(); } });
})();
