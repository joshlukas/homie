// Ansichten hinter „Heute“: Notizen (Gedächtnis), Gesehen (Mehr) und der Trainingskalender (Gesundheit). Alle lesen denselben Abruf (/api/tag);
// welche gezeichnet wird, sagt <main data-ansicht>. Alles, was vom Assistenten kommt, geht durch esc(), bevor es ins HTML kommt.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const fmtDay = (iso) => new Date(iso + "T12:00").toLocaleDateString("de-DE", {weekday: "short", day: "2-digit", month: "2-digit"});
const fmtTime = (iso) => new Date(iso).toLocaleString("de-DE", {weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
const eur = (n) => n.toLocaleString("de-DE", {style: "currency", currency: "EUR"});
const today = () => new Date().toLocaleDateString("sv-SE");
function card(title, color, rows, opts = {}) {
  const body = rows.length ? `<ul>${rows.join("")}</ul>` : `<p class="empty">${esc(opts.empty || "Nichts im gewählten Zeitraum.")}</p>`;
  return `<article class="card${opts.wide ? " wide" : ""}${opts.cls ? " " + opts.cls : ""}" style="--c:${color}"><h2><i></i>${esc(title)}${opts.note ? `<em>${esc(opts.note)}</em>` : ""}</h2>${opts.extra || ""}${body}</article>`;
}
const ziel = $("#ansicht"), art = ziel.dataset.ansicht;
let tage = 7;
try { tage = Number(localStorage.getItem("homie.notizen.tage")) || 7; } catch (e) {}

function notizen(d) {
  const ab = new Date(); ab.setDate(ab.getDate() - (d.tage - 1));
  const abIso = ab.toLocaleDateString("sv-SE"), E = (d.eintraege || []).filter((e) => (e.tag || "") >= abIso);
  const t0 = today(), gestern = new Date(); gestern.setDate(gestern.getDate() - 1);
  const tagName = (iso) => iso === t0 ? "Heute" : iso === gestern.toLocaleDateString("sv-SE") ? "Gestern" : new Date(iso + "T12:00").toLocaleDateString("de-DE", {weekday: "long", day: "numeric", month: "numeric"});
  const notiertK = [];
  const artName = {essen: "Essen", einkauf: "Einkauf", sport: "Sport", medien: "Medien", ueberlegung: "Gedanke", notiz: "Notiz", befinden: "Befinden", erinnerung: "Erinnerung", frage: "Frage", fuer_claude: "An Claude", aufgabe: "Aufgabe", termin: "Termin"};
  const artFarbe = {essen: "var(--lime)", einkauf: "var(--teal)", sport: "var(--good)", medien: "var(--pink)", ueberlegung: "var(--accent)", notiz: "var(--sky)", befinden: "var(--warn)", erinnerung: "var(--warn)", frage: "var(--teal)", fuer_claude: "var(--bad)", aufgabe: "var(--accent)", termin: "var(--sky)"};
  const feed = E.filter((e) => artName[e.typ]).sort((a, b) => (b.zeit || "").localeCompare(a.zeit || ""));
  const zusatz = (e) => { const x = e.daten || {}, t = [];
    if (x.betrag_eur != null) t.push(eur(x.betrag_eur));
    if (x.dauer_min) t.push(x.dauer_min + " min");
    if (x.distanz_km) t.push(x.distanz_km + " km");
    if (x.faellig) t.push("bis " + fmtDay(x.faellig));
    if (x.datum && e.typ === "termin") t.push(fmtDay(x.datum) + (x.uhrzeit ? " " + x.uhrzeit : ""));
    if (e.typ === "fuer_claude") t.push(x.status || "offen");
    const lang = x.antwort ? `<details class="rest"><summary>Antwort${x.modell ? " von " + esc(x.modell) : ""}</summary><p>${esc(x.antwort)}</p></details>` : "";
    const hinweis = [x.cospend ? "Cospend: " + x.cospend : "", x.yamtrack ? "Yamtrack: " + x.yamtrack : ""].filter(Boolean).map((s) => `<small>${esc(s)}</small>`).join("");
    return t.map((s) => `<span class="tag">${esc(s)}</span>`).join("") + hinweis + lang; };
  if (feed.length) {
    const tage = [];
    feed.forEach((e) => { const l = tage[tage.length - 1]; if (l && l.tag === e.tag) l.e.push(e); else tage.push({tag: e.tag, e: [e]}); });
    const geld = feed.filter((e) => e.typ === "essen" || e.typ === "einkauf").reduce((s, e) => s + ((e.daten || {}).betrag_eur || 0), 0);
    notiertK.push(`<article class="card wide" style="--c:var(--accent)"><h2><i></i>Notiert<em>${feed.length} Einträge${geld ? " · " + eur(geld) + " eingesprochene Ausgaben" : ""}</em></h2>${tage.map((t) =>
      `<h3 class="atag">${esc(tagName(t.tag))}</h3><ul class="feed">${t.e.map((e) => `<li style="--t:${artFarbe[e.typ]}"><em>${artName[e.typ]}</em><span>${esc(e.text)}${zusatz(e)}</span></li>`).join("")}</ul>`).join("")}</article>`);
  }
  const aufnahmen = E.filter((e) => e.typ === "aufnahme");
  if (aufnahmen.length) notiertK.push(card("Aufnahmen im Wortlaut", "var(--faint)", aufnahmen.map((e) =>
    `<li>${esc(e.text)}<small>${fmtTime(e.zeit)} · ${e.daten.foto ? "Foto" : Math.floor((e.daten.sekunden || 0) / 60) + ":" + String((e.daten.sekunden || 0) % 60).padStart(2, "0") + " min"}${e.daten.privat ? " · privat" : ""}</small><details><summary>${e.daten.foto ? "Bildbeschreibung" : "Wortlaut"}</summary><p>${esc(e.daten.wortlaut)}</p></details></li>`),
    {wide: true}));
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
  ziel.innerHTML = window.__tr.alle.length ? `<article class="card wide trkarte" style="--c:var(--good)"><div id="trkal"></div></article>` : `<p class="empty">Noch keine Trainings.</p>`;
  trainingZeichnen();
}

async function laden() {
  document.querySelectorAll(".seg button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.d) === tage)));
  try {
    const r = await fetch("/api/tag?tage=" + (art === "notizen" ? tage : 30), {cache: "no-store"});
    if (r.redirected || !(r.headers.get("Content-Type") || "").includes("json")) { location.reload(); return; }      // Anmeldung abgelaufen
    ({notizen, gesehen, training})[art](await r.json());
  } catch (e) {
    console.error(e);
    ziel.innerHTML = `<p class="err">Das kann gerade nicht angezeigt werden: ${esc(e.message)}</p>`;
  }
}
document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
  tage = Number(b.dataset.d);
  try { localStorage.setItem("homie.notizen.tage", tage); } catch (e) {}
  laden();
}));

// Trainingskalender: ein Monat als Raster, darüber die Zahlen fürs Jahr, darunter das Jahr in zwölf Säulen
function trainingZeichnen() {
  const el = document.getElementById("trkal"), T = window.__tr;
  if (!el || !T) return;
  const nf = (v, n = 0) => Number(v).toLocaleString("de-DE", {minimumFractionDigits: n, maximumFractionDigits: n});
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const heute = new Date(), hIso = iso(heute), jahr = heute.getFullYear();
  if (!T.monat) T.monat = hIso.slice(0, 7);
  const [mj, mm] = T.monat.split("-").map(Number);
  const jeTag = {};
  T.alle.forEach((x) => (jeTag[x.tag] = jeTag[x.tag] || []).push(x));
  const imJahr = T.alle.filter((x) => x.tag.startsWith(jahr + "-")), imMonat = T.alle.filter((x) => x.tag.startsWith(T.monat));
  const minJahr = imJahr.reduce((a, x) => a + (x.dauer_min || 0), 0);
  const letzter = T.alle.length ? T.alle.reduce((a, x) => x.tag > a ? x.tag : a, "") : null;
  const seit = letzter ? Math.round((new Date(hIso) - new Date(letzter)) / 864e5) : null;
  const mo = new Date(heute); mo.setDate(heute.getDate() - ((heute.getDay() + 6) % 7));
  const woche = T.alle.filter((x) => x.tag >= iso(mo)).length;
  const mName = new Date(mj, mm - 1, 1).toLocaleDateString("de-DE", {month: "long", year: "numeric"});
  const abHinweis = T.ab && T.ab.startsWith(jahr + "-") && T.ab > jahr + "-01-07" ? `Daten liegen erst ab ${fmtDay(T.ab)} vor` : "bis heute";
  // Raster: Wochen von Montag bis Sonntag, rechts die Summe der Woche gegen das Ziel von drei
  const erster = new Date(mj, mm - 1, 1), start = new Date(erster); start.setDate(1 - ((erster.getDay() + 6) % 7));
  let zellen = "";
  for (let w = 0; w < 6; w++) {
    const tage = [...Array(7)].map((_, i) => { const d = new Date(start); d.setDate(start.getDate() + w * 7 + i); return d; });
    if (w && tage[0].getMonth() !== mm - 1) break;
    let n = 0;
    zellen += tage.map((d) => {
      const k = iso(d), tr = jeTag[k], innen = d.getMonth() === mm - 1;
      if (tr) n += tr.length;
      const min = tr ? tr.reduce((a, x) => a + (x.dauer_min || 0), 0) : 0;
      return `<div class="trtag${innen ? "" : " aussen"}${tr ? " hat" : ""}${k === hIso ? " heute" : ""}${k > hIso ? " zukunft" : ""}"${tr ? ` title="${esc(tr.map((x) => x.art + (x.titel ? " · " + x.titel : "") + (x.dauer_min ? " · " + x.dauer_min + " min" : "")).join("\n"))}"` : ""}><b>${d.getDate()}</b>${tr ? `<small>${min ? min + " min" : "✓"}</small>` : ""}</div>`;
    }).join("") + `<div class="trwoche${n >= 3 ? " voll" : n ? " teil" : ""}">${tage[0] > heute ? "" : n + "×"}</div>`;
  }
  const monate = [...Array(12)].map((_, i) => { const k = `${mj}-${String(i + 1).padStart(2, "0")}`; return {k, n: T.alle.filter((x) => x.tag.startsWith(k)).length, name: new Date(mj, i, 1).toLocaleDateString("de-DE", {month: "short"}).replace(".", "")}; });
  const maxM = Math.max(1, ...monate.map((m) => m.n));
  const jahre = [...new Set(T.alle.map((x) => x.tag.slice(0, 4)).concat(String(jahr)))].sort();
  el.innerHTML = `
    <div class="trzahlen">
      <div class="gross"><b>${imJahr.length}</b><span>Trainings in ${jahr}<small>${abHinweis}</small></span></div>
      <div><b>${T.alle.filter((x) => x.tag.startsWith(hIso.slice(0, 7))).length}</b><span>diesen Monat</span></div>
      <div><b>${woche} von 3</b><span>diese Woche</span></div>
      <div><b>${nf(minJahr / 60, 0)} h</b><span>Trainingszeit ${jahr}</span></div>
      <div><b>${seit == null ? "–" : seit === 0 ? "heute" : seit === 1 ? "gestern" : "vor " + seit + " Tagen"}</b><span>letztes Training</span></div>
    </div>
    <div class="trflex">
      <div class="trmonat">
        <div class="trkopf"><button data-trm="-1" aria-label="Monat zurück">‹</button><strong>${mName}<small>${imMonat.length} ${imMonat.length === 1 ? "Training" : "Trainings"}</small></strong><button data-trm="1" aria-label="Monat vor"${T.monat >= hIso.slice(0, 7) ? " disabled" : ""}>›</button></div>
        <div class="trraster"><span>Mo</span><span>Di</span><span>Mi</span><span>Do</span><span>Fr</span><span>Sa</span><span>So</span><span title="Trainings in der Woche, Ziel sind drei">Wo.</span>${zellen}</div>
        <p class="trleg"><span><i class="hat"></i>Training</span><span><i class="heute"></i>heute</span><span><i class="voll"></i>Wochenziel 3 erreicht</span></p>
      </div>
      <div class="trjahr">
        <div class="trjkopf">${jahre.map((j) => `<button data-trj="${j}"${Number(j) === mj ? ' aria-pressed="true"' : ""}>${j}</button>`).join("")}<span>Trainings je Monat</span></div>
        <div class="trsaeulen">${monate.map((m) => `<button data-trk="${m.k}" class="${m.k === T.monat ? "an" : ""}${m.k > hIso.slice(0, 7) ? " zukunft" : ""}" aria-label="${m.name}: ${m.n} Trainings"><em>${m.n || ""}</em><i style="height:${Math.round(m.n / maxM * 100)}%"></i><span>${m.name}</span></button>`).join("")}</div>
        <ul class="trliste">${imMonat.slice().sort((a, b) => b.beginn.localeCompare(a.beginn)).map((x) => `<li><b>${new Date(x.tag).toLocaleDateString("de-DE", {weekday: "short", day: "numeric", month: "numeric"})}</b><span>${esc(x.art)}${x.titel ? " · " + esc(x.titel) : ""}</span><span class="tag">${x.dauer_min ? x.dauer_min + " min" : "ohne Dauer"}</span></li>`).join("") || '<li class="leer">Kein Training in diesem Monat.</li>'}</ul>
      </div>
    </div>`;
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-trm],[data-trk],[data-trj]"), T = window.__tr;
  if (!b || !T) return;
  if (b.dataset.trk) T.monat = b.dataset.trk;
  else if (b.dataset.trj) T.monat = b.dataset.trj + "-" + (Number(b.dataset.trj) === new Date().getFullYear() ? String(new Date().getMonth() + 1).padStart(2, "0") : "12");
  else { const [j, m] = T.monat.split("-").map(Number), d = new Date(j, m - 1 + Number(b.dataset.trm), 1); T.monat = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; }
  trainingZeichnen();
});
laden();
