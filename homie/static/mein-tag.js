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

function render(d) {
  const G = {agenda: [], ampeln: [], wichtig: [], geld: null, kopf: "", ...(d.guide || {})};
  $("#errors").innerHTML = (d.fehler || []).map((f) => `<p class="err">${esc(f)}</p>`).join("");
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
      if (adr) { const im = bt.querySelector("img"); im.onerror = () => { bt.hidden = true; }; im.src = adr; bt.href = adr; }
    }
  });

  teil("Geld", () => {
    const g = G.geld, k = $("#geldkopf");
    k.hidden = !g;
    if (!g) return;
    k.className = "geldkopf " + (g.ton || "");
    const vor2 = new Date(); vor2.setDate(vor2.getDate() - 2);
    const stand = g.stand && g.stand <= iso(vor2) ? ` · Kontostand vom ${kurzTag(g.stand)}` : "";
    k.innerHTML = g.frei < 0 ? `<b>−${eur0(-g.frei)}</b><span>fehlen bis Monatsende${esc(stand)}</span>`
      : `<b>${eur0(g.frei)} <small>frei</small></b><span>${eur0(g.je_tag)} pro Tag bis Monatsende${esc(stand)}</span>`;
  });

  // Nur was Aufmerksamkeit braucht; ist alles im Rahmen, steht hier nichts.
  teil("Hinweise", () => {
    $("#hinweise").hidden = !G.wichtig.length;
    $("#hinweise").innerHTML = G.wichtig.map((h) => `<p class="${esc(h.ton)}">${stark(h.text)}</p>`).join("");
  });

  teil("Als Nächstes", () => {
    const heute = iso(new Date()), m = new Date(); m.setDate(m.getDate() + 1);
    const wann = (a) => (!a.tag ? "" : a.tag === heute ? "heute" : a.tag === iso(m) ? "morgen" : kurzTag(a.tag)) + (a.wann ? " " + a.wann : "");
    const L = G.agenda.filter((a) => a.art !== "posten");          // Abbuchungen stehen in der Rechnung unter „Geld“
    const rest = L.slice(3);                                        // der Ort eines Termins steht nur in der aufgeklappten Liste
    const zeile = (a, i, alle) => `<li class="${a.dringend ? "dringend" : ""}"><span>${esc(a.titel)}${a.zusatz && a.zusatz !== "Aufgabe" && (alle === rest || a.art !== "termin") ? `<small>${esc(a.zusatz)}</small>` : ""}</span><time>${esc(wann(a))}</time></li>`;
    $("#agenda").innerHTML = `<h2>Als Nächstes</h2>` + (L.length ? `<ul class="zeilen">${L.slice(0, 3).map(zeile).join("")}</ul>` : `<p class="empty">In den nächsten sieben Tagen steht nichts an.</p>`)
      + (rest.length ? `<details${agendaOffen ? " open" : ""}><summary>${rest.length} weitere</summary><ul class="zeilen">${rest.map(zeile).join("")}</ul></details>` : "");
    const auf = $("#agenda details");
    if (auf) auf.addEventListener("toggle", () => { agendaOffen = auf.open; });
  });

  teil("Training und Schritte", () => {
    const zeile = (name, weg, text) => { const t = G.ampeln.find((a) => a.bereich === name); return t ? `<a class="zeile" href="${weg}"><span>${name}</span><span class="${esc(t.ton)}">${esc(text(t))}</span></a>` : ""; };
    $("#koerper").innerHTML = zeile("Training", "/m/gesundheit/training", (t) => `${t.wert} ${t.text}`) + zeile("Schritte", "/m/gesundheit", (t) => `${t.wert} ${t.text}`);
  });

  teil("Entscheidungen", () => { fragen = sammeln(d, G).filter((f) => !erledigt.has(f.art + f.id)); frageZeigen(); });
}

// Alles, was auf ein Ja oder Nein wartet, als eine Liste. Gezeigt wird immer nur eine Frage.
function sammeln(d, G) {
  const aus = [], F = d.finanzen || {}, g = d.gesundheit || {}, P = d.profil || {};
  // Betrag einer Sprachnotiz passt nicht zum bisherigen Preis: vermutlich verhört, also nachfragen statt buchen.
  for (const f of (d.cospend && d.cospend.betrag_fragen) || [])
    aus.push({art: "betrag", id: f.id, titel: `${f.titel}: Welcher Betrag stimmt?`, neben: `Verstanden: ${eur(f.gesagt)}, sonst: ${eur(f.ueblich)}`, ja: eur(f.ueblich), nein: eur(f.gesagt)});
  for (const u of (F.cospend_offen && F.cospend_offen.liste) || [])
    aus.push({art: "finanzen", id: u.id, titel: `${u.name} ${eur(u.betrag)} teilen?`, neben: `Kartenkauf vom ${kurzTag(u.tag)}`, ja: "Teilen", nein: "Nicht teilen"});
  for (const v of g.training_vorschlaege || [])
    aus.push({art: "training", id: v.id, titel: "War das ein Training?", neben: `${kurzTag(v.tag)}, ${v.von} bis ${v.bis} Uhr, etwa ${v.dauer_min} Minuten`, ja: "Ja, eintragen", nein: "Nein"});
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
  return aus;
}
function frageZeigen() {
  const k = $("#entscheiden");
  if (stelle >= fragen.length) stelle = 0;
  const f = fragen[stelle];
  k.hidden = !f;
  if (!f) { k.innerHTML = ""; return; }
  k.innerHTML = `<p><b>${esc(f.titel)}</b><small>${esc(f.neben)}</small></p>
    <div class="knoepfe">${f.link ? `<a href="${esc(f.link)}" target="_blank" rel="noopener noreferrer">Google Kalender</a>` : ""}<button type="button" data-ja="1"${f.link ? ' class="zweit"' : ""}>${esc(f.ja)}</button>${f.nein ? `<button type="button" data-ja="0">${esc(f.nein)}</button>` : ""}${fragen.length > 1 ? `<button type="button" class="spaeter" data-spaeter>Später</button><span>${stelle + 1} von ${fragen.length}</span>` : ""}</div>`;
}
$("#entscheiden").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button"), f = fragen[stelle];
  if (!b || !f) return;
  if ("spaeter" in b.dataset) { stelle++; frageZeigen(); return; }
  erledigt.add(f.art + f.id);
  fragen.splice(stelle, 1); frageZeigen();                          // gleich die nächste zeigen, gespeichert wird nebenher
  try {
    const r = await fetch("/api/tag/entscheid/" + f.art, {method: "POST", headers: {"Content-Type": "application/json", "X-Homie-CSRF": document.body.dataset.csrf},
      body: JSON.stringify({id: f.id, annehmen: b.dataset.ja === "1"})});
    const j = await r.json();
    if (!j.ok) throw new Error(j.fehler || "abgelehnt");
  } catch (e) {
    erledigt.delete(f.art + f.id);
    await load();
    $("#errors").insertAdjacentHTML("beforeend", `<p class="err">„${esc(f.titel)}“ wurde nicht gespeichert: ${esc(e.message)}</p>`);
    return;
  }
  if (!fragen.length) load();
});

async function load() {
  try {
    const r = await fetch("/api/tag?tage=7", {cache: "no-store"});
    if (r.redirected || !(r.headers.get("Content-Type") || "").includes("json")) { location.reload(); return; }      // Anmeldung abgelaufen
    render(await r.json());
  } catch (e) {
    console.error(e);
    $("#errors").innerHTML = `<p class="err">Daten konnten nicht geladen werden: ${esc(e.message)}</p>`;
  }
}
load();
setInterval(() => { if (document.visibilityState === "visible") load(); }, 60000);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") load(); });
