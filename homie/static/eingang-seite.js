"use strict";
// Seite „Eingang“: ein Feld zum Ablegen, darunter die Liste – zuerst, was noch auf diesem Gerät wartet, dann was Homie hat.
const $ = (id) => document.getElementById(id);
const form = $("wurf"), feld = $("wurftext"), wahlfeld = $("wurfdatei"), lage = $("wurflage"), GRENZE = Number(form.dataset.grenze);
const MB = 1024 * 1024;
let gewaehlt = [], server = null, geraet = [], papierkorb = false, offen = "", zuletzt = "";

function el(art, klasse, text) { const e = document.createElement(art); if (klasse) e.className = klasse; if (text != null) e.textContent = text; return e; }
const knopf = (text, tun, klasse = "leise") => { const b = el("button", klasse, text); b.type = "button"; b.addEventListener("click", tun); return b; };
const groesse = (n) => n < 1024 ? n + " Byte" : n < MB ? Math.round(n / 1024) + " KB" : (n / MB).toLocaleString("de-DE", {maximumFractionDigits: n < 10 * MB ? 1 : 0}) + " MB";
function wann(ms) {
  const d = new Date(ms), h = new Date(), g = new Date(); g.setDate(g.getDate() - 1);
  if (d.toDateString() === h.toDateString()) return "heute, " + d.toLocaleTimeString("de-DE", {hour: "2-digit", minute: "2-digit"});
  return d.toDateString() === g.toDateString() ? "gestern" : d.toLocaleDateString("de-DE", {day: "numeric", month: "numeric", ...(d.getFullYear() === h.getFullYear() ? {} : {year: "numeric"})});
}
const sage = (text, art) => { lage.textContent = text; lage.className = "lage" + (art ? " " + art : ""); };

// ---------- Ablegen ----------
const istAuszug = (d) => /\.(csv|xlsx)$/i.test(d.name) || /csv|spreadsheet|excel/.test(d.type);
const istFoto = (d) => /^image\/(jpeg|png|webp)$/.test(d.type);
const ziel = () => (form.querySelector("input[name=ziel]:checked") || {value: ""}).value;
const HINWEIS = {
  "": "Unverschlüsselt gespeichert, bitte keine Passwörter ablegen.",
  notiz: "Das Original bleibt hier, der Assistent wertet eine Kopie aus. Je nach Einstellung nutzt er dafür eine KI außerhalb deines Heimnetzes.",
  beleg: "Das Original bleibt hier, der Assistent wertet eine Kopie aus und kann daraus eine Buchung machen. Je nach Einstellung nutzt er dafür eine KI außerhalb deines Heimnetzes.",
  auszug: "Geht nur an „Geld“ und wird hier nicht aufbewahrt.",
};
function passt(z) {
  const text = feld.value.trim();
  if (!z || (!text && !gewaehlt.length)) return true;
  if (z === "notiz") return !!text && !gewaehlt.length;
  return !text && gewaehlt.every(z === "beleg" ? istFoto : istAuszug);
}
// Die Auswahl wird nie von selbst umgestellt, höchstens zurück auf „Nur ablegen“, wenn sie zum Inhalt nicht passt.
function pruefen() {
  form.querySelectorAll("input[name=ziel]").forEach((r) => { r.disabled = !passt(r.value); });
  if (!passt(ziel())) form.querySelector('input[name=ziel][value=""]').checked = true;
  $("wurfhinweis").textContent = HINWEIS[ziel()];
  $("wurfknopf").textContent = {"": "Ablegen", notiz: "Als Notiz ablegen", beleg: "Beleg auswerten", auszug: "Einlesen"}[ziel()];
  $("wurfliste").replaceChildren(...gewaehlt.map((d, n) => {
    const li = el("li"); li.append(el("span", "", d.name || "Datei ohne Namen"), el("small", "", groesse(d.size)), knopf("Entfernen", () => { gewaehlt.splice(n, 1); pruefen(); }, "text"));
    return li;
  }));
}
function waehlen(dateien) { gewaehlt.push(...dateien); sage(""); pruefen(); form.scrollIntoView({block: "nearest"}); }
async function auszug(datei) {
  sage("Lese den Kontoauszug ein …");
  let r, j = null;
  try { r = await fetch("/m/finanzen/import", {method: "POST", body: datei, signal: AbortSignal.timeout(90000), headers: {"Content-Type": "application/octet-stream", "X-Homie-CSRF": Eingang.csrf}}); j = await r.json().catch(() => null); }
  catch (_) { throw new Error("Keine Verbindung zu Homie. Der Kontoauszug wurde nicht aufbewahrt, bitte noch einmal versuchen."); }
  if (!j) throw new Error("Bitte neu anmelden und noch einmal versuchen.");
  if (!r.ok || !j.ok) throw new Error(j.fehler || "Fehler " + r.status);
  return `${j.konto || "Konto"}: ${j.zeilen} Umsätze gelesen, ${j.neu} davon neu.`;
}
form.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const text = feld.value, z = ziel(), k = $("wurfknopf");
  if (k.disabled) return;      // Strg+Enter zweimal: Das Formular lässt sich auch bei gesperrtem Knopf abschicken
  if (!text.trim() && !gewaehlt.length) return sage("Füge etwas ein oder wähle eine Datei.", "warn");
  const zuGross = gewaehlt.find((d) => d.size > GRENZE);
  if (zuGross) return sage(`„${zuGross.name}“ ist zu groß. Homie nimmt höchstens ${groesse(GRENZE)} je Datei an.`, "schlecht");
  if (z === "notiz" && new Blob([text.trim()]).size > 20000) return sage("Die Notiz ist zu lang (höchstens etwa 20.000 Zeichen). Du kannst sie nur ablegen oder teilen.", "warn");
  k.disabled = true;
  try {
    if (z === "auszug") {
      const m = [];
      // Während des Einlesens lässt sich die Auswahl ändern: genau die gesendete Datei herausnehmen und die Liste mit ihren Nummern neu zeichnen.
      while (gewaehlt.length) { const d = gewaehlt[0]; m.push(await auszug(d)); gewaehlt = gewaehlt.filter((x) => x !== d); pruefen(); }
      sage(m.join(" "), "gut");
    }
    else {
      const dateien = gewaehlt, l = dateien.map((d) => EingangLager.datei(d, "auswahl", z));
      if (text.trim()) l.push(EingangLager.text(text, "einfuegen", z));
      // Sofort leeren: Was während des Sicherns dazukommt, gehört schon zur nächsten Ablage.
      gewaehlt = []; feld.value = ""; pruefen();
      try { await Eingang.ablegen(l); sage(""); } catch (f) { gewaehlt = [...dateien, ...gewaehlt]; feld.value = [text, feld.value].filter(Boolean).join("\n"); throw f; }
    }
    form.querySelector('input[name=ziel][value=""]').checked = true;
  } catch (e) { sage(e.message, "schlecht"); }
  k.disabled = false; pruefen();
});
feld.addEventListener("input", () => { sage(""); pruefen(); });
feld.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) form.requestSubmit(); });
form.addEventListener("change", (e) => { if (e.target.name === "ziel") pruefen(); });
form.querySelectorAll("[data-wahl]").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.wahl === "foto") { wahlfeld.accept = "image/*"; wahlfeld.setAttribute("capture", "environment"); } else { wahlfeld.removeAttribute("accept"); wahlfeld.removeAttribute("capture"); }
  wahlfeld.value = ""; wahlfeld.click();
}));
wahlfeld.addEventListener("change", () => waehlen([...wahlfeld.files]));
// Eingefügte Dateien und Bildschirmfotos kommen in die Auswahl; gespeichert wird erst mit dem Knopf.
document.addEventListener("paste", (e) => { const d = [...(e.clipboardData ? e.clipboardData.files : [])]; if (d.length) { e.preventDefault(); waehlen(d); } });
Eingang.gezogen(waehlen);

// ---------- Liste ----------
const BILD = {link: "M10 14a4 4 0 0 0 6 .5l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6-.5l-3 3a4 4 0 0 0 6 6l1-1", text: "M5 7h14M5 12h14M5 17h8",
  datei: "M7 3h7l5 5v11a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zm7 0v5h5", bild: "M5 5h14v14H5zM5 16l4-4 3 3 3-4 4 5M9 9h.01"};
function zeile(e, stand, klasse, neben) {
  const li = el("li", klasse), art = el("span", "art"), s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), p = document.createElementNS(s.namespaceURI, "path");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); p.setAttribute("d", BILD[e.art === "datei" && (e.mime || "").startsWith("image/") ? "bild" : e.art] || BILD.datei); s.append(p); art.append(s);
  li.dataset.id = e.id;
  li.append(art, el("b", "", e.titel), el("em", "", stand), el("small", "", neben.filter(Boolean).join(" · ")));
  return li;
}
const sorte = (e) => {
  if (e.art !== "datei") return e.art === "link" ? "Link" : "Text";
  const m = e.mime || "", x = /\.([a-z0-9]{1,5})$/i.exec(e.titel || "");
  return m.startsWith("image/") ? "Bild" : m.startsWith("video/") ? "Video" : m.startsWith("audio/") ? "Ton" : x ? x[1].toUpperCase() : "Datei";
};
function wartende(e) {
  const anteil = Eingang.laufend.get(e.id), laeuft = anteil !== undefined;
  const li = zeile(e, !e.frei ? "Noch nicht bestätigt" : e.halt ? "Fehler" : laeuft ? (anteil ? anteil + " %" : "Wird übertragen") : "Wartet auf diesem Gerät", e.halt ? "fehler" : laeuft ? "laeuft" : "wartet", [sorte(e), groesse(e.inhalt.size), wann(e.angelegt)]);
  if (laeuft) { const b = el("i"); b.style.setProperty("--anteil", anteil + "%"); li.append(b); }
  if (e.fehler && !laeuft) li.append(el("small", "", e.fehler));
  if (!e.frei) li.append(el("small", "", "Das kam nicht aus der Homie-App. Lege es nur ab, wenn du es selbst geteilt hast."));
  if (!laeuft) {
    const t = el("div", "tun");
    if (!e.frei) t.append(knopf("Ablegen", async () => { await EingangLager.aendern(e.id, {frei: true}); await laden(); Eingang.senden(); }));
    else t.append(knopf("Erneut versuchen", async () => { await Eingang.freigeben(e.id); Eingang.senden(); }));
    t.append(knopf("Original herunterladen", () => {
      const a = el("a"); a.href = URL.createObjectURL(e.inhalt); a.download = e.name || (e.titel.replace(/[^\p{L}\p{N} _-]/gu, "").slice(0, 60) || "Text") + ".txt"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    }), knopf("Vom Gerät entfernen", async () => { if (confirm(`„${e.titel}“ ist nicht in Homie. Wirklich von diesem Gerät entfernen?`)) { await EingangLager.weg(e.id); laden(); } }));
    li.append(t);
  }
  return li;
}
const WEITER = {notiz: "Notiz", beleg: "Beleg"};
function gespeicherte(e) {
  const w = e.weiter_stand, schlecht = e.zustand === "fehler", weiterSchlecht = w === "gescheitert" || w === "unklar";
  const li = zeile(e, schlecht ? "Fehler" : w === "gescheitert" ? "Nicht ausgewertet" : w === "unklar" ? "Auswertung unklar" : w === "wartet" || w === "laeuft" ? "Geht an den Assistenten" : "Gespeichert",
    schlecht ? "fehler" : weiterSchlecht ? "wartet" : w === "wartet" || w === "laeuft" ? "" : "ok",
    [sorte(e), e.art === "link" ? e.vorschau.replace(/^https?:\/\/(www\.)?/i, "").split(/[/?#]/)[0] : e.art === "datei" ? groesse(e.groesse) : "", wann(e.angelegt * 1000),
      w === "fertig" ? `als ${WEITER[e.weiter]} an den Assistenten` : "", e.schon_am ? "schon abgelegt am " + new Date(e.schon_am * 1000).toLocaleDateString("de-DE", {day: "numeric", month: "numeric"}) + "" : ""]);
  if (schlecht) li.append(el("small", "", e.fehler));
  if (weiterSchlecht) li.append(el("small", "", (w === "unklar" ? "Vielleicht hat der Assistent es schon bekommen. Schau erst in deinen Notizen nach. " : "Das Original ist gespeichert. ") + e.weiter_text));
  if (offen === e.id || weiterSchlecht) {
    const t = el("div", "tun");
    if (papierkorb) t.append(knopf("Wiederherstellen", () => tun(e.id + "/wiederherstellen")), knopf("Endgültig löschen", () => { if (confirm(`„${e.titel}“ endgültig löschen? Das lässt sich nicht rückgängig machen.`)) tun(e.id + "/endgueltig"); }));
    else {
      if (weiterSchlecht && form.dataset.weiter) t.append(knopf(w === "unklar" ? "Trotzdem noch einmal" : "Erneut versuchen", () => tun(`${e.id}/weiter/${e.weiter}${w === "unklar" ? "?trotzdem=1" : ""}`)));
      if (offen === e.id) {
        if (e.art === "link" && /^https?:\/\//i.test(e.vorschau)) { const a = el("a", "knopf leise", "Öffnen"); a.href = e.vorschau.trim(); a.target = "_blank"; a.rel = "noopener noreferrer"; t.append(a); }
        const a = el("a", "knopf leise", "Herunterladen"); a.href = `/eingang/${e.id}/original`; a.setAttribute("download", ""); t.append(a);
        if (!w && !schlecht && form.dataset.weiter) {
          if (e.art !== "datei") t.append(knopf("Als Notiz auswerten", () => tun(e.id + "/weiter/notiz")));
          else if (/^image\/(jpeg|png|webp)$/.test(e.mime)) t.append(knopf("Als Beleg auswerten", () => tun(e.id + "/weiter/beleg")));
        }
        t.append(knopf("Löschen", async () => { if (await tun(e.id + "/loeschen")) rueckgaengig(e); }));
      }
    }
    if (t.children.length) li.append(t);
  }
  const b = li.querySelector("b"); b.tabIndex = 0; b.setAttribute("role", "button"); b.setAttribute("aria-expanded", String(offen === e.id));
  const auf = () => { offen = offen === e.id ? "" : e.id; zeichnen(); };
  li.addEventListener("click", (x) => { if (!x.target.closest("button, a") && !String(getSelection())) auf(); });
  b.addEventListener("keydown", (x) => { if (x.key === "Enter" || x.key === " ") { x.preventDefault(); auf(); } });
  return li;
}
function rueckgaengig(e) {
  const m = $("eingangstand"); m.replaceChildren(el("span", "", `„${e.titel}“ liegt im Papierkorb.`), knopf("Rückgängig", async () => { await tun(e.id + "/wiederherstellen"); m.hidden = true; }));
  m.className = "warte"; m.hidden = false; m.dataset.art = "korb"; m.dataset.id = e.id;
}
async function tun(weg) {
  try {
    const r = await fetch("/api/eingang/" + weg, {method: "POST", headers: {"X-Homie-CSRF": Eingang.csrf}}), j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) throw new Error(j.fehler || (r.status === 403 ? "Bitte die Seite neu laden." : "Fehler " + r.status));
    const m = $("eingangstand");      // „liegt im Papierkorb“ stimmt nicht mehr, sobald mit demselben Eintrag etwas anderes geschieht
    if (m.dataset.art === "korb" && weg.startsWith(m.dataset.id + "/")) m.hidden = true;
    await laden(); return true;
  } catch (e) { sage(e instanceof TypeError ? "Keine Verbindung zu Homie." : e.message, "schlecht"); await laden(); return false; }
}
function zeichnen() {
  const L = $("eingangliste"), eintraege = server ? server.eintraege : [];
  // Die Liste wird neu aufgebaut; wer mit der Tastatur unterwegs ist, soll dabei an seiner Stelle bleiben.
  const vorher = document.activeElement && document.activeElement.closest("#eingangliste li"), stelle = vorher && [...vorher.querySelectorAll("[tabindex], button, a")].indexOf(document.activeElement);
  L.replaceChildren(...(papierkorb ? [] : [...geraet].reverse().map(wartende)), ...eintraege.map(gespeicherte));
  if (vorher) { const li = [...L.children].find((x) => x.dataset.id === vorher.dataset.id), n = li && [...li.querySelectorAll("[tabindex], button, a")]; if (n) (n[stelle] || n[0]).focus({preventScroll: true}); }
  L.hidden = !L.children.length;
  $("eingangleer").hidden = !L.hidden || !server; $("eingangleer").textContent = papierkorb ? "Der Papierkorb ist leer." : "Noch nichts abgelegt.";
  const k = $("korb"); k.hidden = !papierkorb && !(server && server.papierkorb); k.textContent = papierkorb ? "Zurück zum Eingang" : `Papierkorb (${server ? server.papierkorb : 0})`;
  $("mehr").hidden = !(server && server.weitere);
  const m = $("eingangstand");
  if (geraet.length) {
    m.className = "warte"; m.dataset.art = "warten"; m.hidden = false;
    m.replaceChildren(el("span", "", Eingang.sperre === "anmelden" ? "Zum Übertragen bitte neu anmelden. Alles bleibt auf diesem Gerät." : Eingang.sperre === "neuladen" ? "Zum Übertragen bitte die Seite neu laden. Alles bleibt auf diesem Gerät."
      : (geraet.length === 1 ? "Eine Ablage ist" : geraet.length + " Ablagen sind") + (geraet.every((e) => !e.frei) ? " noch nicht bestätigt." : " noch nicht in Homie. Lass Homie offen, bis alles übertragen ist.")));
    if (Eingang.sperre) m.append(knopf(Eingang.sperre === "anmelden" ? "Anmelden" : "Neu laden", () => { location.href = Eingang.sperre === "anmelden" ? "/login" : "/eingang"; }, ""));
  } else if (m.dataset.art === "warten") m.hidden = true;
}
// Lädt so viele Einträge, wie gerade zu sehen sind (mehr = einen Abschnitt dazu), damit Älteres beim Auffrischen nicht verschwindet.
async function laden(mehr = false) {
  const nr = laden.nr = (laden.nr || 0) + 1, korb = papierkorb, soll = (server ? server.eintraege.length : 0) + (mehr === true ? 1 : 0);
  geraet = await EingangLager.alle().catch(() => []);
  try {
    let neu = null;
    do {
      const vor = neu ? neu.eintraege[neu.eintraege.length - 1].nr : 0, r = await fetch(`/api/eingang?vor=${vor}${korb ? "&papierkorb=1" : ""}`);
      if (r.status === 401 && nr === laden.nr) { clearTimeout(laden.uhr); zeichnen(); sage("Bitte neu anmelden (Seite neu laden).", "schlecht"); return; }      // nicht alle drei Sekunden vergeblich weiterfragen
      if (!r.ok) { neu = null; break; }
      const j = await r.json();
      neu = neu ? {...j, eintraege: [...neu.eintraege, ...j.eintraege]} : j;
    } while (neu.weitere && neu.eintraege.length && neu.eintraege.length < soll);
    if (nr !== laden.nr) return;      // inzwischen läuft ein neuerer Abruf, vielleicht für die andere Ansicht
    if (neu) server = neu;
  } catch (_) { if (nr !== laden.nr) return; /* sonst bleibt die Liste, wie sie war */ }
  zeichnen();
  clearTimeout(laden.uhr);
  if (server && server.eintraege.some((e) => ["wartet", "laeuft"].includes(e.weiter_stand))) laden.uhr = setTimeout(laden, 3000);
}
Eingang.hoeren(async (was, id) => {
  if (was === "anteil") {      // nur die eine Zahl ändern, sonst springt die Liste beim Senden
    const n = Eingang.laufend.get(id); if (zuletzt === id + n) return; zuletzt = id + n;
    const li = [...geraet].reverse().findIndex((e) => e.id === id), z = li >= 0 && !papierkorb && $("eingangliste").children[li];
    if (z && z.classList.contains("laeuft")) { z.querySelector("em").textContent = n + " %"; const b = z.querySelector("i"); if (b) b.style.setProperty("--anteil", n + "%"); return; }
  }
  if (was === "ordner") sage("Ordner gehen nicht, bitte als ZIP ablegen.", "warn");
  else await laden();
});
$("korb").addEventListener("click", () => { papierkorb = !papierkorb; offen = ""; server = null; laden(); });
$("mehr").addEventListener("click", () => laden(true));

// ---------- Teilen: Ist dieses Gerät bereit? ----------
(async () => {
  const p = $("teilen"), android = /Android/.test(navigator.userAgent);
  if (!android) return;
  const bereit = "serviceWorker" in navigator && EingangLager.inApp() && await Promise.race([navigator.serviceWorker.ready.then(() => true), new Promise((j) => setTimeout(j, 4000, false))]);
  p.textContent = bereit ? "Schneller geht es aus jeder App: „Teilen“ antippen und Homie wählen." : "Damit Homie im „Teilen“-Menü anderer Apps erscheint: im Browsermenü „App installieren“ wählen (nur über https).";
  p.hidden = false;
})();
const auftrag = new URLSearchParams(location.search), geteilt = auftrag.get("geteilt");
if (geteilt && EingangLager.inApp()) EingangLager.freigeben(geteilt).then(() => Eingang.senden()).catch(() => {});
const als = form.querySelector(`input[name=ziel][value="${{notiz: "notiz", beleg: "beleg", auszug: "auszug"}[auftrag.get("als")] || "x"}"]`);
if (als) { als.checked = true; if (als.value === "notiz") feld.focus(); }
if (location.search) history.replaceState(null, "", "/eingang");
pruefen(); laden();
