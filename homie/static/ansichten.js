// Ansichten hinter „Heute“: Notizen (Gedächtnis), Gesehen (Mehr) und der Trainingskalender (Gesundheit). Alle lesen denselben Abruf (/api/tag);
// welche gezeichnet wird, sagt #ansicht (data-ansicht). Alles, was vom Assistenten kommt, geht durch esc(), bevor es ins HTML kommt.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const fmtDay = (iso) => new Date(iso + "T12:00").toLocaleDateString("de-DE", {weekday: "short", day: "2-digit", month: "2-digit"});
const fmtTime = (iso) => new Date(iso).toLocaleString("de-DE", {weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
const eur = (n) => n.toLocaleString("de-DE", {style: "currency", currency: "EUR"});
const today = () => new Date().toLocaleDateString("sv-SE");
const card = (title, color, rows) => `<article class="card wide" style="--c:${color}"><h2><i></i>${esc(title)}</h2><ul>${rows.join("")}</ul></article>`;
const ziel = $("#ansicht"), art = ziel.dataset.ansicht;
let tage = 7;
try { tage = Number(localStorage.getItem("homie.notizen.tage")) || 7; } catch (e) {}

function notizen(d) {
  const ab = new Date(); ab.setDate(ab.getDate() - (d.tage - 1));
  const abIso = ab.toLocaleDateString("sv-SE"), E = (d.eintraege || []).filter((e) => (e.tag || "") >= abIso);
  const t0 = today(), gestern = new Date(); gestern.setDate(gestern.getDate() - 1);
  const tagName = (iso) => iso === t0 ? "Heute" : iso === gestern.toLocaleDateString("sv-SE") ? "Gestern" : new Date(iso + "T12:00").toLocaleDateString("de-DE", {weekday: "long", day: "numeric", month: "numeric"});
  const notiertK = [];
  const artName = {essen: "Essen", einkauf: "Einkauf", sport: "Sport", medien: "Medien", ueberlegung: "Gedanke", notiz: "Notiz", befinden: "Befinden", erinnerung: "Erinnerung", frage: "Frage", fuer_claude: "An Claude", aufgabe: "Aufgabe", einkaufsliste: "Einkaufsliste", termin: "Termin"};
  const artFarbe = {essen: "var(--lime)", einkauf: "var(--teal)", sport: "var(--good)", medien: "var(--pink)", ueberlegung: "var(--accent)", notiz: "var(--sky)", befinden: "var(--warn)", erinnerung: "var(--warn)", frage: "var(--teal)", fuer_claude: "var(--bad)", aufgabe: "var(--accent)", einkaufsliste: "var(--teal)", termin: "var(--sky)"};
  const feed = E.filter((e) => artName[e.typ]).sort((a, b) => (b.zeit || "").localeCompare(a.zeit || ""));
  const zusatz = (e) => { const x = e.daten || {}, t = [];
    // Kontostände von Bildschirmfotos sind keine Ausgabe: Was der Assistent nicht gebucht hat, steht nur mit seiner Begründung da
    if (x.betrag_eur != null && !/^nicht eingetragen/.test(x.cospend || "")) t.push(eur(x.betrag_eur));
    if (x.dauer_min) t.push(x.dauer_min + " min");
    if (x.distanz_km) t.push(x.distanz_km + " km");
    if (e.typ === "aufgabe" && (x.erledigt || x.verworfen)) t.push(x.erledigt ? "erledigt" : "verworfen");
    else if (x.faellig) t.push("bis " + fmtDay(x.faellig));
    if (x.datum && e.typ === "termin") t.push(fmtDay(x.datum) + (x.uhrzeit ? " " + x.uhrzeit : ""));
    if (e.typ === "fuer_claude") t.push(x.status || "offen");
    const lang = x.antwort ? `<details class="rest"><summary>Antwort${x.modell ? " von " + esc(x.modell) : ""}</summary><p>${esc(x.antwort)}</p></details>` : "";
    const hinweis = [x.cospend ? "Cospend: " + x.cospend : "", x.yamtrack ? "Yamtrack: " + x.yamtrack : ""].filter(Boolean).map((s) => `<small>${esc(s)}</small>`).join("");
    return t.map((s) => `<span class="tag">${esc(s)}</span>`).join("") + hinweis + lang; };
  if (feed.length) {
    const tage = [];
    feed.forEach((e) => { const l = tage[tage.length - 1]; if (l && l.tag === e.tag) l.e.push(e); else tage.push({tag: e.tag, e: [e]}); });
    notiertK.push(`<article class="card wide" style="--c:var(--accent)"><h2><i></i>Notiert<em>${feed.length} ${feed.length === 1 ? "Notiz" : "Notizen"}</em></h2>${tage.map((t) =>
      `<h3 class="atag">${esc(tagName(t.tag))}</h3><ul class="feed">${t.e.map((e) => `<li style="--t:${artFarbe[e.typ]}"><em>${artName[e.typ]}</em><span>${esc(e.text)}${zusatz(e)}</span></li>`).join("")}</ul>`).join("")}</article>`);
  }
  const aufnahmen = E.filter((e) => e.typ === "aufnahme");
  if (aufnahmen.length) notiertK.push(card("Aufnahmen im Wortlaut", "var(--faint)", aufnahmen.map((e) =>
    `<li>${esc(e.text)}<small>${fmtTime(e.zeit)} · ${e.daten.foto ? "Foto" : Math.floor((e.daten.sekunden || 0) / 60) + ":" + String((e.daten.sekunden || 0) % 60).padStart(2, "0") + " min"}${e.daten.privat ? " · privat" : ""}</small><details><summary>${e.daten.foto ? "Bildbeschreibung" : "Wortlaut"}</summary><p>${esc(e.daten.wortlaut)}</p></details></li>`)));
  ziel.innerHTML = notiertK.join("") || `<p class="empty">Nichts notiert in diesem Zeitraum.</p>`;
}

function gesehen(d) {
  const y = d.yamtrack, notiertK = [], img = (b) => (b && /^https:\/\//.test(b) ? `<img src="${esc(b)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : "");
  if (y && (y.serien.length || y.zuletzt.length || y.filme.length)) {
    // Zeiten aus Yamtrack sind Weltzeit ohne Kennung
    const wann = (z) => (z ? fmtDay(new Date(z.replace(" ", "T") + "Z").toLocaleDateString("sv-SE")) : "");
    const kachel = (m, zeile) => `<li>${img(m.bild) || "<i></i>"}<b>${esc(m.titel)}</b><span>${zeile}</span><small>${wann(m.zeit)}</small></li>`;
    const stand = {
      laeuft: (s) => (s.staffel ? `Staffel ${s.staffel} · ${s.folgen} ${s.folgen === 1 ? "Folge" : "Folgen"} gesehen` : "läuft"),
      wartet: (s) => `Staffel ${s.staffel} vorgemerkt${s.staffeln_fertig ? " · " + s.staffeln_fertig + (s.staffeln_fertig === 1 ? " Staffel" : " Staffeln") + " gesehen" : ""}`,
      pausiert: (s) => (s.staffel ? `pausiert bei Staffel ${s.staffel}${s.folgen ? " · " + s.folgen + (s.folgen === 1 ? " Folge" : " Folgen") + " gesehen" : ""}` : "pausiert")};
    const spalte = (titel, art) => {
      const L = y.serien.filter((s) => s.art === art);
      return L.length ? `<div><h3>${titel}</h3><ul class="serien">${L.map((s) => `<li>${img(s.bild) || "<i></i>"}<div><b>${esc(s.titel)}</b><small>${stand[art](s)}${s.zuletzt && art !== "wartet" ? " · zuletzt " + wann(s.zuletzt) : ""}</small></div></li>`).join("")}</ul></div>` : "";
    };
    notiertK.push(`<article class="card wide gesehen" style="--c:var(--pink)"><h2><i></i>Gesehen<em>Stand aus Yamtrack</em></h2>
      ${y.zuletzt.length ? `<h3>Zuletzt geschaut</h3><ul class="kacheln">${y.zuletzt.slice(0, 6).map((m) => kachel(m, `Staffel ${m.staffel} · Folge ${m.folge}`)).join("")}</ul>` : ""}
      <div class="spalten">${spalte("Gerade dran", "laeuft")}${spalte("Wartet auf die nächste Staffel", "wartet")}${spalte("Pausiert", "pausiert")}</div>
      ${y.filme.length ? `<h3>Filme</h3><ul class="kacheln klein">${y.filme.slice(0, 6).map((m) => kachel(m, m.wertung ? `Wertung ${String(m.wertung).replace(".", ",")} von 10` : "Film")).join("")}</ul>` : ""}
    </article>`);
  }
  ziel.innerHTML = notiertK.join("") || `<p class="empty">Noch nichts eingetragen.</p>`;
}

function training(d) {
  const g = d.gesundheit || {};
  window.__tr = {alle: g.training_alle || g.training || [], ab: g.daten_ab, stand: g.export_stand, monat: null};
  ziel.innerHTML = window.__tr.alle.length ? `<div id="trkal"></div>` : `<p class="empty">Noch keine Trainings.</p>`;
  trainingZeichnen();
}

let lauf = 0;                             // Nummer des jüngsten Abrufs: Nur er darf zeichnen, sonst stünden die 90 Tage unter dem Knopf „7 Tage“
async function laden() {
  const nr = ++lauf;
  document.querySelectorAll(".seg button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.d) === tage)));
  try {
    const r = await fetch("/api/tag?tage=" + (art === "notizen" ? tage : 30), {cache: "no-store"});
    if (nr !== lauf) return;
    if (r.status !== 401 && !r.ok) throw new Error("Homie antwortet mit Fehler " + r.status);
    if (r.status === 401 || r.redirected || !(r.headers.get("Content-Type") || "").includes("json")) { location.reload(); return; }      // Anmeldung abgelaufen
    const d = await r.json();
    if (nr === lauf) ({notizen, gesehen, training})[art](d);
  } catch (e) {
    if (nr !== lauf) return;
    console.error(e);
    ziel.innerHTML = `<p class="err">Das kann gerade nicht angezeigt werden: ${esc(e.message)}</p>`;
  }
}
document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
  tage = Number(b.dataset.d);
  try { localStorage.setItem("homie.notizen.tage", tage); } catch (e) {}
  laden();
}));

// Trainingskalender: eine Zeile mit Zahlen, der Monat als Raster, das Jahr als zwölf Säulen. Ein Tipp auf einen Tag nennt das Training.
function trainingZeichnen() {
  const el = document.getElementById("trkal"), T = window.__tr;
  if (!el || !T) return;
  const iso = (d) => d.toLocaleDateString("sv-SE"), heute = new Date(), hIso = iso(heute), jahr = heute.getFullYear();
  if (!T.monat) T.monat = hIso.slice(0, 7);
  const [mj, mm] = T.monat.split("-").map(Number), jeTag = {};
  T.alle.forEach((x) => (jeTag[x.tag] = jeTag[x.tag] || []).push(x));
  const anzahl = (anfang) => T.alle.filter((x) => x.tag.startsWith(anfang)).length;
  const mo = new Date(heute); mo.setDate(heute.getDate() - ((heute.getDay() + 6) % 7));
  const woche = T.alle.filter((x) => x.tag >= iso(mo)).length, stunden = Math.round(T.alle.filter((x) => x.tag.startsWith(jahr + "-")).reduce((a, x) => a + (x.dauer_min || 0), 0) / 60);
  if (!T.tag || !T.tag.startsWith(T.monat)) T.tag = Object.keys(jeTag).filter((k) => k.startsWith(T.monat)).sort().pop() || null;
  const erster = new Date(mj, mm - 1, 1), start = new Date(erster); start.setDate(1 - ((erster.getDay() + 6) % 7));
  let zellen = "";
  for (let w = 0; w < 6; w++) {      // Wochen von Montag bis Sonntag, rechts die Zahl der Trainings (Ziel: drei)
    const tage = [...Array(7)].map((_, i) => { const d = new Date(start); d.setDate(start.getDate() + w * 7 + i); return d; });
    if (w && tage[0].getMonth() !== mm - 1) break;
    let n = 0;
    zellen += tage.map((d) => {
      const k = iso(d), tr = jeTag[k], kl = `trtag${d.getMonth() === mm - 1 ? "" : " aussen"}${tr ? " hat" : ""}${k === hIso ? " heute" : ""}${k > hIso ? " zukunft" : ""}`;
      if (tr) n += tr.length;
      const min = tr ? tr.reduce((a, x) => a + (x.dauer_min || 0), 0) : 0, inhalt = `<b>${d.getDate()}</b>${tr ? `<small>${min ? min + " min" : "✓"}</small>` : ""}`;
      return tr && d.getMonth() === mm - 1 ? `<button type="button" class="${kl}" data-trt="${k}" aria-pressed="${k === T.tag}" aria-label="${d.getDate()}., Training${min ? ", " + min + " Minuten" : ""}">${inhalt}</button>` : `<div class="${kl}">${inhalt}</div>`;
    }).join("") + `<div class="trwoche${n >= 3 ? " voll" : ""}">${tage[0] > heute ? "" : n + "/3"}</div>`;
  }
  const monate = [...Array(12)].map((_, i) => { const k = `${mj}-${String(i + 1).padStart(2, "0")}`; return {k, n: anzahl(k), name: new Date(mj, i, 1).toLocaleDateString("de-DE", {month: "short"}).replace(".", "")}; });
  const maxM = Math.max(1, ...monate.map((m) => m.n)), jahre = [...new Set(T.alle.map((x) => x.tag.slice(0, 4)).concat(String(jahr)))].sort();
  const text = (jeTag[T.tag] || []).map((x) => `${esc(x.art || "Training")}${x.titel && x.titel !== x.art ? " · " + esc(x.titel) : ""}${x.dauer_min ? " · " + esc(x.dauer_min) + " min" : ""}`).join("<br>");
  el.innerHTML = `
    <p class="trzahlen"><b>${woche} von 3</b> diese Woche · <b>${anzahl(hIso.slice(0, 7))}</b> diesen Monat · <b>${anzahl(jahr + "-")}</b> in ${jahr}${stunden ? ` (${stunden} Stunden)` : ""}</p>
    <div class="trflex">
      <div>
        <div class="trkopf"><button data-trm="-1" aria-label="Monat zurück">‹</button><strong>${erster.toLocaleDateString("de-DE", {month: "long", year: "numeric"})}</strong><button data-trm="1" aria-label="Monat vor"${T.monat >= hIso.slice(0, 7) ? " disabled" : ""}>›</button></div>
        <div class="trraster"><span>Mo</span><span>Di</span><span>Mi</span><span>Do</span><span>Fr</span><span>Sa</span><span>So</span><span></span>${zellen}</div>
        <p class="trtext">${text ? `<b>${fmtDay(T.tag)}</b> ${text}` : "Kein Training in diesem Monat."}</p>
      </div>
      <div>
        <div class="trjahre">${jahre.map((j) => `<button type="button" data-trj="${j}" aria-pressed="${Number(j) === mj}">${j}</button>`).join("")}</div>
        <div class="trsaeulen">${monate.map((m) => `<button type="button" data-trk="${m.k}" class="${m.k === T.monat ? "an" : ""}"${m.k > hIso.slice(0, 7) ? " disabled" : ""} aria-label="${m.name}: ${m.n} Trainings"><em>${m.n || ""}</em><i style="height:${Math.round(m.n / maxM * 100)}%"></i><span>${m.name}</span></button>`).join("")}</div>
      </div>
    </div>`;
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-trm],[data-trk],[data-trj],[data-trt]"), T = window.__tr;
  if (!b || !T) return;
  if (b.dataset.trt) T.tag = b.dataset.trt;
  else if (b.dataset.trk) T.monat = b.dataset.trk;
  else if (b.dataset.trj) T.monat = b.dataset.trj + "-" + (Number(b.dataset.trj) === new Date().getFullYear() ? String(new Date().getMonth() + 1).padStart(2, "0") : "12");
  else { const [j, m] = T.monat.split("-").map(Number), d = new Date(j, m - 1 + Number(b.dataset.trm), 1); T.monat = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; }
  const [name, wert] = Object.entries(b.dataset).find(([k]) => /^tr[mkjt]$/.test(k));
  trainingZeichnen();
  (document.querySelector(`#trkal [data-${name}="${wert}"]:not(:disabled)`) || document.querySelector('#trkal [data-trm="-1"]'))?.focus({preventScroll: true});      // neu gezeichnet: die Tastatur bleibt auf demselben Knopf
});
laden();
