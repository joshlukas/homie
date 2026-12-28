// „Heute“ – eine Bildschirmseite: was noch frei ist, was ansteht, was auf ein Ja oder Nein wartet. Alles kommt aus einem Abruf (/api/tag).
// Einzelheiten stehen auf den Seiten Geld, Gedächtnis › Notizen und Gesundheit. Alles, was vom Assistenten kommt, geht durch esc(), bevor es ins HTML kommt.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const stark = (s) => esc(s).replace(/\[\[(.+?)\]\]/g, "<b>$1</b>");
const iso = (d) => d.toLocaleDateString("sv-SE");
const kurzTag = (t) => new Date(t + "T12:00").toLocaleDateString("de-DE", {weekday: "short", day: "numeric", month: "numeric"});
const eur = (v) => Number(v).toLocaleString("de-DE", {minimumFractionDigits: 2, maximumFractionDigits: 2}) + " €";
const eur0 = (v) => Math.round(v).toLocaleString("de-DE") + " €";
let fragen = [], stelle = 0;              // offene Entscheidungen und die, die gerade zu sehen ist
const erledigt = new Set();               // gerade beantwortet: nicht noch einmal zeigen, bis der Assistent es auch weiß
let agendaOffen = false;
let lauf = 0;                             // Nummer des jüngsten Abrufs: Nur er darf zeichnen, eine überholte Antwort zeigt sonst wieder den alten Stand
let meldung = {nr: 0, text: ""};          // was ein Knopf nicht geschafft hat; bleibt stehen, bis ein später begonnener Abruf zeichnet

// Fehlerleiste neu zeichnen (nr = Abruf, der gerade zeichnet)
function fehlerZeigen(html, nr) { $("#errors").innerHTML = html + (meldung.nr >= nr && meldung.text ? `<p class="err">${esc(meldung.text)}</p>` : ""); }
function melden(text) { meldung = {nr: lauf, text}; $("#errors").insertAdjacentHTML("beforeend", `<p class="err">${esc(text)}</p>`); }
// Abgemeldet (401) oder in einem anderen Tab neu angemeldet, dann ist die Sicherheitsmarke dieser Seite veraltet (403, reiner Text).
const abgelaufen = (r) => r.status === 401 || r.status === 403;
const NEU_LADEN = "Bitte die Seite neu laden.";

// Bild des Tages: Der Ausschnitt richtet sich nach den Gesichtern (d.bildfokus, Anteile des Bildes). Ist ein Kopf für das breite Band zu groß,
// wird so weit herausgezoomt, dass er ganz zu sehen ist; die Seiten füllt dann dasselbe Bild, weich gezeichnet.
let fokus = [];
function bildAusrichten() {
  const bt = $("#bildtag"), im = bt.querySelector(".motiv"), B = bt.clientWidth, H = bt.clientHeight, b = im.naturalWidth, h = im.naturalHeight;
  if (!B || !H || !b || !h) return;
  const voll = Math.max(B / b, H / h);
  let mass = voll, mx = b / 2, my = h * 0.42;                          // ohne Gesicht: Mitte, etwas höher
  if (fokus.length === 4) {
    const [l, o, r, u] = fokus, g = (u - o) * h, oben = Math.max(0, o * h - 0.35 * g), unten = Math.min(h, u * h + 0.12 * g);      // Platz für Haare und Kinn
    const passt = H / (unten - oben);
    if (passt * 1.08 < voll) mass = Math.max(passt, H / h);
    mx = (l + r) / 2 * b; my = (oben + unten) / 2;
  }
  const breit = b * mass, hoch = h * mass, grenze = (v, min) => Math.min(0, Math.max(min, v)), schmal = breit < B - 1,
    ziel = B * (fokus.length !== 4 ? 0.5 : B < 500 ? 0.74 : 0.62);                      // Gesichter etwas nach rechts: links unten steht das Datum
  im.style.width = breit + "px"; im.style.height = hoch + "px";
  im.style.left = (schmal ? Math.max(0, Math.min(B - breit, ziel - mx * mass)) : grenze(ziel - mx * mass, B - breit)) + "px";
  im.style.top = grenze(H / 2 - my * mass, H - hoch) + "px";
  bt.classList.toggle("schmal", schmal);
}
new ResizeObserver(bildAusrichten).observe($("#bildtag"));

function render(d, nr) {
  const G = {agenda: [], ampeln: [], wichtig: [], geld: null, kopf: "", ...(d.guide || {})};
  fehlerZeigen((d.fehler || []).map((f) => `<p class="err">${esc(f)}</p>`).join(""), nr);
  // Jeder Teil wird für sich gezeichnet: Fehlt einem etwas, meldet nur er sich – der Rest bleibt stehen.
  const teil = (name, fn) => {
    try { fn(); } catch (e) {
      console.error("Heute, Teil „" + name + "“:", e);
      $("#errors").insertAdjacentHTML("beforeend", `<p class="err">${esc(name)} kann gerade nicht angezeigt werden.</p>`);
    }
  };

  teil("Kopf", () => {
    $("#sub").textContent = new Date().toLocaleDateString("de-DE", {weekday: "long", day: "numeric", month: "long"});
    const bt = $("#bildtag"), adr = d.bild ? "/api/bild-des-tages?v=" + encodeURIComponent(d.bild) : "";
    if (bt.dataset.v !== adr) {
      bt.dataset.v = adr; bt.hidden = !adr;
      if (adr) { const im = bt.querySelector(".motiv"); im.onerror = () => { bt.hidden = true; }; im.onload = bildAusrichten; im.src = adr; bt.querySelector(".weich").src = adr; bt.href = adr; }
    }
    if (fokus + "" !== (d.bildfokus || []) + "") { fokus = d.bildfokus || []; bildAusrichten(); }
  });

  teil("Geld", () => {
    const g = G.geld, k = $("#geldkopf");
    k.hidden = !g;
    if (!g) return;
    k.className = "karte geldkopf " + (g.ton || "");
    const vor2 = new Date(); vor2.setDate(vor2.getDate() - 2);
    const stand = g.stand && g.stand <= iso(vor2) ? `<em>Stand ${esc(kurzTag(g.stand))}</em>` : "";
    // Der Balken teilt das freie Geld: was bis Monatsende üblicherweise noch ausgegeben wird und was dann übrig bleibt.
    const m = ((d.finanzen || {}).prognose || {}).monatsende || {}, ueb = Number(m.ueblich_rest), rest = Number(m.uebrig);
    const balken = g.frei > 0 && ueb >= 0 && Number.isFinite(rest) ? `<i class="geldbalken" aria-hidden="true"><u style="width:${Math.min(100, Math.round(100 * ueb / g.frei))}%"></u></i>
      <span class="leg"><span>üblich noch ${eur0(ueb)}</span><span class="${rest < 0 ? "fehlt" : ""}">${rest < 0 ? "es fehlen " + eur0(-rest) : "übrig " + eur0(rest)}</span></span>` : "";
    k.innerHTML = `<span class="oben"><span>${g.frei < 0 ? "Fehlt bis Monatsende" : "Frei bis Monatsende"}</span>${stand}</span>
      <span class="zahl"><b>${eur0(Math.abs(g.frei))}</b>${g.frei < 0 ? "" : `<small>${eur0(g.je_tag)} pro Tag</small>`}</span>${balken}`;
  });

  // Nur was Aufmerksamkeit braucht; ist alles im Rahmen, steht hier nichts.
  teil("Hinweise", () => {
    $("#hinweise").hidden = !G.wichtig.length;
    $("#hinweise").innerHTML = G.wichtig.map((h) => `<p class="${esc(h.ton)}">${stark(h.text)}</p>`).join("");
  });

  teil("Als Nächstes", () => {
    $("#aufgabe-auf").hidden = !d.aufgabenliste || d.aufgabenliste.stand === "fehlt";      // ohne Liste in Home Assistant gibt es nichts, wohin eine Aufgabe käme
    if ($("#aufgabe-auf").hidden && !neu.elements.text.value) formularZeigen(false);      // Angefangenes bleibt stehen
    const heute = iso(new Date()), m = new Date(); m.setDate(m.getDate() + 1);
    const wann = (a) => [a.tag === heute ? "heute" : a.tag === iso(m) ? "morgen" : "", a.wann ? a.wann + " Uhr" : ""].filter(Boolean).join(", ");
    const L = G.agenda.filter((a) => a.art !== "posten");          // Abbuchungen stehen in der Rechnung unter „Geld“
    const rest = L.slice(3);
    const blatt = (a) => { if (!a.tag) return `<i class="kal leer"></i>`; const t = new Date(a.tag + "T12:00"); return `<i class="kal${a.tag === heute ? " heute" : ""}"><small>${t.toLocaleDateString("de-DE", {weekday: "short"}).replace(".", "")}</small>${t.getDate()}</i>`; };
    const zeile = (a) => `<li class="${a.dringend ? "dringend" : ""}">${blatt(a)}<span>${esc(a.titel)}<small>${esc([wann(a), a.zusatz !== "Aufgabe" ? a.zusatz : ""].filter(Boolean).join(" · "))}</small></span>${a.art === "aufgabe" && a.id ? `<button type="button" class="haken" data-aufgabe="${esc(a.id)}" title="Aufgabe abhaken">Erledigt</button>` : ""}</li>`;
    $("#agenda").innerHTML = (L.length ? `<ul class="zeilen">${L.slice(0, 3).map(zeile).join("")}</ul>` : `<p class="empty">In den nächsten sieben Tagen steht nichts an.</p>`)
      + (rest.length ? `<details${agendaOffen ? " open" : ""}><summary>${rest.length} weitere</summary><ul class="zeilen">${rest.map(zeile).join("")}</ul></details>` : "");
    const auf = $("#agenda details");
    if (auf) auf.addEventListener("toggle", () => { agendaOffen = auf.open; });
  });

  teil("Einkaufsliste", () => {
    const n = d.einkauf_offen || 0, e = $("#einkauf");
    e.hidden = !n;
    e.innerHTML = `<b>Einkaufsliste</b><span>${n} offen</span>`;
  });

  teil("Training und Schritte", () => {
    const g = d.gesundheit || {}, hier = iso(new Date()), ampel = (n) => G.ampeln.find((a) => a.bereich === n);
    const kachel = (a, weg, name, zahl, neben, bild) => a ? `<a class="karte kachel ${esc(a.ton)}" href="${weg}"><span>${name}</span><b>${esc(zahl)} <small>${esc(neben)}</small></b>${bild}</a>` : "";
    // Training: die Woche als sieben Punkte. Schritte: die letzten sieben Tage als Säulen.
    const mo = new Date(); mo.setDate(mo.getDate() - ((mo.getDay() + 6) % 7));
    const hat = new Set((g.training_alle || g.training || []).map((x) => x.tag));
    const woche = [..."MDMDFSS"].map((b, i) => { const t = new Date(mo); t.setDate(mo.getDate() + i); const k = iso(t); return `<i class="${hat.has(k) ? "hat" : ""}${k === hier ? " heute" : ""}">${b}</i>`; }).join("");
    const L = (g.tage || []).slice(-7), hoch = Math.max(1, ...L.map((t) => t.schritte || 0));
    const saeulen = L.map((t) => `<i class="${t.tag === hier ? "heute" : ""}" style="height:${Math.max(6, Math.round(100 * (t.schritte || 0) / hoch))}%"></i>`).join("");
    const t = ampel("Training"), s = ampel("Schritte");
    $("#koerper").innerHTML = kachel(t, "/m/gesundheit/training", "Training", t && t.wert, "", `<span class="woche" aria-hidden="true">${woche}</span>`)
      + kachel(s, "/m/gesundheit", "Schritte", s && s.wert, s ? s.text.replace("heute · Schnitt", "Ø") : "", `<span class="saeulen" aria-hidden="true">${saeulen}</span>`);
  });

  teil("Entscheidungen", () => { fragen = sammeln(d, G).filter((f) => !erledigt.has(f.art + f.id)); frageZeigen(); });
}

// Alles, was auf ein Ja oder Nein wartet, als eine Liste. Gezeigt wird immer nur eine Frage.
function sammeln(d, G) {
  const aus = [], F = d.finanzen || {}, g = d.gesundheit || {}, P = d.profil || {};
  // Betrag einer Sprachnotiz passt nicht zum bisherigen Preis: vermutlich verhört, also nachfragen statt buchen.
  for (const f of (d.cospend && d.cospend.betrag_fragen) || [])
    aus.push({art: "betrag", id: f.id, titel: `${f.titel}: Welcher Betrag stimmt?`, neben: `Verstanden: ${eur(f.gesagt)}, sonst: ${eur(f.ueblich)}`, ja: eur(f.ueblich), nein: eur(f.gesagt)});
  // Online-Bestellung aus einer Bestellmail: Ja trägt sie je zur Hälfte in die gemeinsame Ausgabenliste ein.
  for (const k of (d.belege && d.belege.kaeufe) || [])
    aus.push({art: "kauf", id: k.id, titel: `${k.name} ${eur(k.betrag)} teilen?`, neben: [`Bestellt am ${kurzTag(k.tag)}`, k.kategorie, k.artikel].filter(Boolean).join(" · "), ja: "Teilen", nein: "Nicht teilen"});
  for (const u of (F.cospend_offen && F.cospend_offen.liste) || [])
    aus.push({art: "finanzen", id: u.id, titel: `${u.name} ${eur(u.betrag)} teilen?`, neben: `Kartenkauf vom ${kurzTag(u.tag)}`, ja: "Teilen", nein: "Nicht teilen"});
  for (const v of g.training_vorschlaege || [])
    aus.push({art: "training", id: v.id, titel: "War das ein Training?", neben: `${kurzTag(v.tag)}, ${v.von} bis ${v.bis} Uhr, etwa ${v.dauer_min} Minuten`, ja: "Ja, eintragen", nein: "Nein"});
  // Überfällige Aufgabe: abhaken oder verwerfen, sonst bleibt sie zwei Wochen lang als überfällig stehen.
  for (const a of G.aufgaben_fragen || [])
    aus.push({art: "aufgabe", id: a.id, titel: `${a.titel}: erledigt?`, neben: `Aufgabe, fällig war ${kurzTag(a.faellig)}`, ja: "Erledigt", nein: "Verwerfen"});
  // Eingesprochener Termin, der nicht im Kalender steht. Home Assistant liest den Kalender nur; eingetragen wird er deshalb mit einem vorausgefüllten Formular.
  for (const t of G.termin_fragen || []) {
    const tag = t.datum.replaceAll("-", ""), bis = new Date(t.datum + "T12:00"); bis.setDate(bis.getDate() + 1);
    const h = t.uhrzeit ? Number(t.uhrzeit.slice(0, 2)) : 0, zeit = t.uhrzeit && h < 23 ? `${tag}T${t.uhrzeit.replace(":", "")}00/${tag}T${String(h + 1).padStart(2, "0")}${t.uhrzeit.slice(3)}00` : `${tag}/${iso(bis).replaceAll("-", "")}`;
    aus.push({art: "termin", id: t.id, titel: `${t.titel} in den Kalender?`, neben: `Eingesprochen für ${kurzTag(t.datum)}${t.uhrzeit ? " " + t.uhrzeit : ""}`, ja: "Erledigt",
      link: "https://calendar.google.com/calendar/render?action=TEMPLATE&text=" + encodeURIComponent(t.titel) + "&dates=" + zeit});
  }
  const was = {ergaenzen: "Ins Profil aufnehmen?", ersetzen: "Im Profil ändern?", streichen: "Aus dem Profil streichen?"};
  for (const v of P.vorschlaege || [])
    aus.push({art: "profil", id: v.id, titel: was[v.art] || was.ergaenzen, neben: `„${v.art === "streichen" ? v.alt : v.neu}“` + (v.art === "ersetzen" && v.alt ? ` statt „${v.alt}“` : ""), ja: "Ja", nein: "Nein"});
  // Mail, bei der der Beleg-Dienst nicht sicher ist: Ja legt sie als Blatt in Paperless ab, Nein lässt sie liegen.
  for (const b of (d.belege && d.belege.fragen) || [])
    aus.push({art: "beleg", id: b.id, titel: `Mail von ${b.von}: Als Beleg ablegen?`, neben: `„${b.betreff}“ · ${kurzTag(b.tag)}` + (b.betrag ? ` · ${eur(b.betrag)}` : ""), ja: "Ja, ablegen", nein: "Nein"});
  return aus;
}
function frageZeigen() {
  const k = $("#entscheiden"), drin = k.contains(document.activeElement) && document.activeElement.textContent;
  if (stelle >= fragen.length) stelle = 0;
  const f = fragen[stelle];
  k.hidden = !f;
  if (!f) { k.innerHTML = ""; return; }
  k.innerHTML = `<p><b>${esc(f.titel)}</b><small>${esc(f.neben)}</small></p>
    <div class="knoepfe">${f.link ? `<a href="${esc(f.link)}" target="_blank" rel="noopener noreferrer">Google Kalender</a>` : ""}<button type="button" data-ja="1"${f.link ? ' class="zweit"' : ""}>${esc(f.ja)}</button>${f.nein ? `<button type="button" data-ja="0">${esc(f.nein)}</button>` : ""}${fragen.length > 1 ? `<button type="button" class="spaeter" data-spaeter>Später</button><span>${stelle + 1} von ${fragen.length}</span>` : ""}</div>`;
  if (drin) { const n = [...k.querySelectorAll("button, a")]; (n.find((x) => x.textContent === drin) || k.querySelector("[data-spaeter]") || n[0]).focus({preventScroll: true}); }      // neu gezeichnet: die Tastatur bleibt hier
}
// Neue Aufgabe. Die Marke bleibt bis zum Erfolg dieselbe: Zweimal gedrückt oder nach einem Aussetzer noch einmal gesendet legt nichts doppelt an.
const neu = $("#aufgabe-neu");
let marke = "", markeFuer = "";
function formularZeigen(an) { neu.hidden = !an; $("#aufgabe-auf").setAttribute("aria-expanded", String(an)); }
$("#aufgabe-auf").addEventListener("click", () => { formularZeigen(neu.hidden); if (!neu.hidden) neu.elements.text.focus(); });
neu.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { formularZeigen(false); $("#aufgabe-auf").focus(); } });
neu.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const text = neu.elements.text.value.trim(), faellig = neu.elements.faellig.value, knopf = neu.querySelector("[type=submit]"), err = neu.querySelector(".err");
  if (!text || knopf.disabled) return;
  if (markeFuer !== text + "|" + faellig) {
    markeFuer = text + "|" + faellig;
    marke = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  const sperren = (an) => { knopf.disabled = an; neu.elements.text.readOnly = neu.elements.faellig.readOnly = an; };
  sperren(true); err.hidden = true;
  let da = false;                        // hat Homie geantwortet?
  try {
    const r = await fetch("/api/tag/aufgabe", {method: "POST", headers: {"Content-Type": "application/json", "X-Homie-CSRF": document.body.dataset.csrf}, body: JSON.stringify({text, faellig, marke})});
    if (abgelaufen(r)) { da = true; throw new Error(NEU_LADEN); }
    const j = await r.json();
    da = true;
    if (!j.ok) throw new Error(j.fehler || "abgelehnt");
    markeFuer = ""; neu.reset(); formularZeigen(false); $("#aufgabe-auf").focus();
    agendaOffen = true;                  // die neue Aufgabe steht oft weiter unten: aufgeklappt ist sie zu sehen
    load();
  } catch (e) {
    err.textContent = da ? `Nicht gespeichert: ${e.message}` : "Unklar, ob gespeichert: Homie hat nicht geantwortet. Unverändert noch einmal senden legt nichts doppelt an.";
    err.hidden = false;
    if (!da) load();
  }
  sperren(false);
});
// Aufgabe in „Als Nächstes“ abhaken
$("#agenda").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button[data-aufgabe]");
  if (!b) return;
  b.disabled = true;
  try {
    const r = await fetch("/api/tag/entscheid/aufgabe", {method: "POST", headers: {"Content-Type": "application/json", "X-Homie-CSRF": document.body.dataset.csrf},
      body: JSON.stringify({id: b.dataset.aufgabe, annehmen: true})});
    if (abgelaufen(r)) throw new Error(NEU_LADEN);
    const j = await r.json();
    if (!j.ok) throw new Error(j.fehler || "abgelehnt");
  } catch (e) {
    await load();                        // erst neu zeichnen, dann melden: sonst wäre die Meldung gleich wieder weg
    melden(`Die Aufgabe wurde nicht abgehakt: ${e.message}`);
    return;
  }
  load();
});
$("#entscheiden").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button"), f = fragen[stelle];
  if (!b || !f) return;
  if ("spaeter" in b.dataset) { stelle++; frageZeigen(); return; }
  erledigt.add(f.art + f.id);
  fragen.splice(stelle, 1); frageZeigen();                          // gleich die nächste zeigen, gespeichert wird nebenher
  try {
    const r = await fetch("/api/tag/entscheid/" + f.art, {method: "POST", headers: {"Content-Type": "application/json", "X-Homie-CSRF": document.body.dataset.csrf},
      body: JSON.stringify({id: f.id, annehmen: b.dataset.ja === "1"})});
    if (abgelaufen(r)) throw new Error(NEU_LADEN);
    const j = await r.json();
    if (!j.ok) throw new Error(j.fehler || "abgelehnt");
  } catch (e) {
    erledigt.delete(f.art + f.id);
    await load();
    melden(`„${f.titel}“ wurde nicht gespeichert: ${e.message}`);
    return;
  }
  if (!fragen.length) load();
});

async function load() {
  const nr = ++lauf;
  try {
    const r = await fetch("/api/tag?tage=7", {cache: "no-store"});
    if (nr !== lauf) return;
    if (r.status !== 401 && !r.ok) throw new Error("Homie antwortet mit Fehler " + r.status);
    if (r.status === 401 || r.redirected || !(r.headers.get("Content-Type") || "").includes("json")) {      // Anmeldung abgelaufen
      // Neu laden führt zur Anmeldung, würde aber eine angefangene Aufgabe verwerfen: Dann nur Bescheid sagen.
      if (neu.elements.text.value) fehlerZeigen(`<p class="err">Die Anmeldung ist abgelaufen. <a href="/login">Bitte neu anmelden</a></p>`, nr);
      else location.reload();
      return;
    }
    const d = await r.json();
    if (nr === lauf) render(d, nr);
  } catch (e) {
    if (nr !== lauf) return;
    console.error(e);
    fehlerZeigen(`<p class="err">Daten konnten nicht geladen werden: ${esc(e.message)}</p>`, nr);
  }
}

// Serverlage: im Normalfall eine Zeile ganz unten. Erst eine Störung rückt nach oben und sagt, was los ist. Eigener Abruf, damit ein hängender Dienst die Seite nicht aufhält.
function lageZeigen(l) {
  const k = $("#server"), P = l.punkte || [], n = (l.bekannt || []).length;
  k.hidden = !l.da;
  k.className = "karte server" + (P.length ? " stoerung" + (P.some((p) => p.ton === "kritisch") ? " kritisch" : "") : "");
  k.innerHTML = P.length
    ? `<a href="/blueprint/dienste">Server</a><ul>${P.slice(0, 3).map((p) => `<li><span>${esc(p.text)}</span><button type="button" data-bekannt="${esc(p.id)}" title="Nicht mehr melden, bis sich daran etwas ändert">Weiß ich</button></li>`).join("")}</ul>${P.length > 3 ? `<a href="/blueprint/dienste">${P.length === 4 ? "1 weiterer Hinweis" : P.length - 3 + " weitere Hinweise"}</a>` : ""}`
    : `<a href="/blueprint/dienste"><i></i><b>Server läuft</b><small>${esc(n ? (n === 1 ? "1 bekannter Hinweis" : n + " bekannte Hinweise") : l.gut)}</small></a>`;
}
async function ladeLage() {
  try {
    const r = await fetch("/api/lage", {cache: "no-store"});
    if (!r.ok || r.redirected) throw new Error("Antwort " + r.status);
    lageZeigen(await r.json());
  } catch (e) { $("#server").hidden = true; }      // Homie selbst ist weg oder die Anmeldung abgelaufen: das meldet schon load(); eine alte grüne Zeile wäre falsch
}
$("#server").addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-bekannt]");
  if (!b) return;
  b.disabled = true;
  try {
    const r = await fetch("/api/lage/bekannt", {method: "POST", headers: {"Content-Type": "application/json", "X-Homie-CSRF": document.body.dataset.csrf}, body: JSON.stringify({id: b.dataset.bekannt})});
    if (!r.ok && r.status !== 404) { b.disabled = false; melden("Der Hinweis wurde nicht vermerkt: " + (abgelaufen(r) ? NEU_LADEN : "Fehler " + r.status)); return; }      // 404: Den Hinweis gibt es nicht mehr, neu zeichnen genügt
  } catch (e) { b.disabled = false; return; }
  ladeLage();
});

const alles = () => { if (document.visibilityState === "visible") { load(); ladeLage(); } };
load(); ladeLage();
setInterval(alles, 60000);
document.addEventListener("visibilitychange", alles);
