// Dokumente – der Dokumentstream. Ein Abruf holt die Liste aller Dokumente; gezeichnet wird nur, was gerade in der Nähe ist.
// Zuerst erscheint das kleine Vorschaubild des Archivs, gleich danach die Seite scharf aus dem PDF. Im Browser wird nichts gespeichert.
(() => {
  const $ = (s) => document.querySelector(s);
  const rolle = $("#rolle"), lineal = $("#lineal"), zeiger = $("#zeiger"), raum = $("#raum"), angaben = $("#angaben"), buehne = $("#buehne");
  const meldung = $("#meldung"), suche = $("#suche"), filter = $("#filter"), aktivLeiste = $("#aktiv"), leser = $("#leser");
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const MON = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
  const MONAT = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
  const NAH = 2, FERN = 8;          // so viele Dokumente um das aktuelle sind gezeichnet bzw. bleiben es
  const GRUPPEN = [["jahr", "Jahr"], ["art", "Art"], ["von", "Absender"], ["tag", "Schlagwort"]];

  let A = [], S = [], archiv = "", aktiv = 0, ziel = 0, zielBis = 0, gezeichnet = new Set();
  let frage = "", F = {}, voll = new Map(), suchlauf = 0, ruhig = false;
  const unterwegs = new Map();      // scharfe Seiten, die gerade laden
  try { localStorage.removeItem("dokumente.ansicht"); } catch (e) {}      // Rest aus der Zeit mit zwei Ansichten
  const schmal = matchMedia("(max-width: 899px) and (min-height: 501px)");

  const tagText = (d) => {
    if (!d) return "ohne Datum";
    const [j, m, t] = d.split("-").map(Number);
    return `${t}. ${MONAT[m - 1] || ""} ${j}`;
  };
  const neuSeit = (d) => d.neu && (Date.now() - new Date(d.neu + "T12:00").getTime()) < 7 * 864e5;
  const bild = (d) => `/m/dokumente/vorschau/${d.id}`;
  const pdf = (d, laden) => `/m/dokumente/pdf/${d.id}${laden ? "?laden=1" : ""}`;

  // ---------- Laden ----------
  async function start() {
    let j;
    try { j = await (await fetch("/api/dokumente", {cache: "no-store"})).json(); } catch (e) { j = {fehler: "Homie ist gerade nicht erreichbar."}; }
    if (j.fehler || !j.dokumente || !j.dokumente.length) {
      meldung.textContent = j.fehler || "Im Archiv liegen noch keine Dokumente.";
      $("#sub").textContent = "";
      return;
    }
    archiv = j.archiv || "";
    A = j.dokumente;
    for (const d of A) d._t = [d.titel, d.von, d.art, d.tags.join(" "), d.datum, tagText(d.datum)].join(" ").toLowerCase();
    filterBauen();
    const merk = location.hash.startsWith("#d") ? Number(location.hash.slice(2)) : 0;
    anwenden(merk);
    rolle.addEventListener("scroll", () => requestAnimationFrame(stand), {passive: true});
    // Ändert sich der Platz (Fenster, Drehen, Filterzeile), bleibt dasselbe Dokument vorn.
    new ResizeObserver(() => { if (!S.length || buehne.hidden) return; linealBauen(); stelleEin(Math.max(0, aktiv)); }).observe(rolle);
    if (document.activeElement === document.body) rolle.focus({preventScroll: true});
  }

  // ---------- Filter und Suche ----------
  function passt(d, worte) {
    if (F.jahr && d.datum.slice(0, 4) !== F.jahr) return false;
    if (F.art && d.art !== F.art) return false;
    if (F.von && d.von !== F.von) return false;
    if (F.tag && !d.tags.includes(F.tag)) return false;
    if (F.eingang && !d.eingang) return false;
    return !worte.length || worte.every((w) => d._t.includes(w)) || voll.has(d.id);
  }

  function anwenden(behalte) {
    const worte = frage.toLowerCase().split(/\s+/).filter(Boolean);
    const vorher = behalte || (S[aktiv] && S[aktiv].id);
    S = A.filter((d) => passt(d, worte));
    const zahl = S.length === A.length ? `${A.length} Dokumente` : `${S.length} von ${A.length} Dokumenten`;
    const spanne = S.length ? ` · ${tagText(S[S.length - 1].datum).replace(/^\d+\. /, "")} bis ${tagText(S[0].datum).replace(/^\d+\. /, "")}` : "";
    $("#sub").textContent = zahl + spanne;
    aktivZeichnen();
    meldung.hidden = S.length > 0;
    buehne.hidden = angaben.hidden = !S.length;
    raum.classList.toggle("volltext", voll.size > 0);
    if (!S.length) { meldung.textContent = "Dazu gibt es keine Dokumente."; aktiv = 0; return; }
    gezeichnet.clear();
    rolle.innerHTML = S.map((_, i) => `<section class="dok" data-i="${i}"></section>`).join("");
    waechter.disconnect();
    for (const s of rolle.children) waechter.observe(s);
    linealBauen();
    stelleEin(Math.max(0, S.findIndex((d) => d.id === vorher)));
  }

  function stelleEin(i) {
    aktiv = -1;
    gehe(i, false);
    stand();
  }

  const wahl = (k, w, n) => `<button type="button" class="wahl" data-f="${k}" data-w="${esc(w)}" aria-pressed="false"><span>${k === "eingang" ? "Posteingang" : esc(w)}</span> <small>${n}</small></button>`;
  function filterBauen() {
    const zaehle = (werte) => { const m = new Map(); for (const w of werte) if (w) m.set(w, (m.get(w) || 0) + 1); return m; };
    const listen = {
      jahr: [...zaehle(A.map((d) => d.datum.slice(0, 4)))].sort((a, b) => b[0].localeCompare(a[0])),
      art: [...zaehle(A.map((d) => d.art))].sort((a, b) => b[1] - a[1]),
      von: [...zaehle(A.map((d) => d.von))].sort((a, b) => b[1] - a[1]).slice(0, 60),
      tag: [...zaehle(A.flatMap((d) => d.tags))].sort((a, b) => b[1] - a[1]).slice(0, 60),
    };
    const eingang = A.filter((d) => d.eingang).length;
    filter.innerHTML = (eingang ? wahl("eingang", "1", eingang) : "") + GRUPPEN.filter(([k]) => listen[k].length).map(([k, titel]) =>
      `<details name="dokfilter"><summary>${titel}</summary><div>${listen[k].map(([w, n]) => wahl(k, w, n)).join("")}</div></details>`).join("");
  }

  function waehle(k, w) {
    F[k] = F[k] === w ? null : w;
    filterKlappen(false);
    anwenden();
  }

  function aktivZeichnen() {
    const an = Object.entries(F).filter(([, w]) => w);
    aktivLeiste.hidden = !an.length;
    aktivLeiste.innerHTML = an.map(([k, w]) => `<button type="button" class="wahl" data-f="${k}" data-w="${esc(w)}" title="Filter entfernen"><span>${k === "eingang" ? "Posteingang" : esc(w)}</span> <small>✕</small></button>`).join("");
    for (const b of filter.querySelectorAll(".wahl")) b.setAttribute("aria-pressed", String(F[b.dataset.f] === b.dataset.w));
    const n = an.length;
    $("#filterknopf").innerHTML = "Filter" + (n ? ` <b>${n}</b>` : "");
  }

  let wartet = 0;
  suche.addEventListener("input", () => {
    frage = suche.value.trim();
    voll = new Map();
    anwenden();
    clearTimeout(wartet);
    const lauf = ++suchlauf;     // auch beim Kürzen und Leeren: eine ältere Antwort gilt dann nicht mehr
    if (frage.length < 3) return;
    // Volltext des Archivs: kommt kurz nach dem Tippen dazu
    wartet = setTimeout(async () => {
      try {
        const j = await (await fetch("/api/dokumente/suche?q=" + encodeURIComponent(frage))).json();
        if (lauf !== suchlauf || !j.treffer) return;
        voll = new Map(j.treffer.map((t) => [t.id, t.auszug.replace(/^[\s.…]+|[\s.…]+$/g, "")]));
        anwenden();
      } catch (e) {}
    }, 280);
  });

  // ---------- Stream ----------
  const marke = (text) => {
    const worte = frage.toLowerCase().split(/\s+/).filter((w) => w.length > 1);
    if (!worte.length) return esc(text);
    const teile = String(text ?? "").split(new RegExp("(" + worte.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "gi"));
    return teile.map((x, i) => (i % 2 ? `<mark>${esc(x)}</mark>` : esc(x))).join("");
  };

  function zeichne(i) {
    const s = rolle.children[i], d = S[i];
    if (!s || !d || gezeichnet.has(i)) return;
    gezeichnet.add(i);
    s.innerHTML = `<div class="blatt" data-lesen="${i}" title="Lesen"><img alt="Erste Seite: ${esc(d.titel)}" decoding="async"></div>`;
    const img = s.querySelector("img");
    const fertig = () => { img.dataset.bereit = "1"; if (ruhig && Math.abs(i - aktiv) <= 1) schaerfe(i); };
    img.onload = () => { img.style.setProperty("--v", img.naturalWidth / img.naturalHeight || 0.707); img.classList.add("da"); fertig(); };
    img.onerror = () => { img.hidden = true; img.after(Object.assign(document.createElement("span"), {className: "leer", textContent: "Keine Vorschau"})); fertig(); };
    img.src = bild(d);
  }

  // Die erste Seite scharf, in der Größe, die dieser Bildschirm braucht (k = lange Kante). Klappt das nicht, bleibt das Vorschaubild stehen.
  function schaerfe(i) {
    const s = rolle.children[i], img = s?.querySelector("img"), d = S[i];
    if (!img || !d || !img.dataset.bereit || img.dataset.scharf) return;
    img.dataset.scharf = "1";
    const kante = (Math.max(img.clientWidth, img.clientHeight) || s.clientHeight) * Math.min(3, devicePixelRatio || 1), neu = new Image();
    unterwegs.set(neu, i);
    neu.onload = () => {
      unterwegs.delete(neu);
      if (!img.isConnected) return;
      s.querySelector(".leer")?.remove();
      img.hidden = false; img.onerror = null; img.src = neu.src;
    };
    neu.onerror = () => unterwegs.delete(neu);
    neu.src = `/m/dokumente/seite/${d.id}?k=${[1400, 2200, 3200].find((x) => x >= kante) || 3200}`;
  }
  // Weitergeblättert: Was noch lädt und nicht mehr gebraucht wird, macht dem aktuellen Dokument Platz.
  function abbrechen() {
    for (const [neu, i] of unterwegs) if (Math.abs(i - aktiv) > 1) {
      neu.onload = neu.onerror = null; neu.src = ""; unterwegs.delete(neu);
      delete rolle.children[i]?.querySelector("img")?.dataset.scharf;
    }
  }

  function angabenZeichnen() {
    const d = S[aktiv], filtern = (k, w) => `<a class="verweis" href="#d${d.id}" data-f="${k}" data-w="${esc(w)}" title="Nur ${esc(w)} zeigen">${marke(w)}</a>`;
    const zeile = [schmal.matches && d.datum ? d.datum.split("-").reverse().join(".") : tagText(d.datum), d.von && filtern("von", d.von), d.art && filtern("art", d.art), d.seiten > 1 && `${d.seiten} Seiten`].filter(Boolean).join(" · ");
    const marken = [neuSeit(d) && `<span class="tag neu">neu</span>`, d.eingang && `<button type="button" class="tag eingang" data-f="eingang" data-w="1">Posteingang</button>`,
      ...d.tags.map((t) => `<button type="button" class="tag" data-f="tag" data-w="${esc(t)}">${marke(t)}</button>`)].filter(Boolean).join("");
    angaben.innerHTML = `<h2>${marke(d.titel)}</h2><p>${zeile}</p>${voll.get(d.id) ? `<p class="auszug">… ${marke(voll.get(d.id))} …</p>` : ""}${marken ? `<div class="marken">${marken}</div>` : ""}
      <div class="tun"><button type="button" class="knopf stark" data-lesen="${aktiv}">Lesen</button><a class="knopf" href="${pdf(d, true)}" download>Laden</a></div>
      <div class="blaettern"><button type="button" data-schritt="-1" aria-label="Neueres Dokument"${aktiv ? "" : " disabled"}>▲</button><button type="button" data-schritt="1" aria-label="Älteres Dokument"${aktiv < S.length - 1 ? "" : " disabled"}>▼</button>
      <span>${aktiv + 1} von ${S.length}</span></div>`;
  }

  const waechter = new IntersectionObserver((es) => {
    for (const e of es) if (e.isIntersecting) zeichne(Number(e.target.dataset.i));
  }, {root: rolle, rootMargin: "150% 0px"});

  function linealBauen() {
    lineal.querySelectorAll("i,span").forEach((x) => x.remove());
    const h = lineal.clientHeight, n = S.length;
    let letzterMonat = "", letztesJahr = "", yMonat = -99, yJahr = -99, html = "";
    S.forEach((d, i) => {
      const y = n > 1 ? 30 + i / (n - 1) * (h - 60) : h / 2, jahr = d.datum.slice(0, 4), monat = d.datum.slice(0, 7);
      if (jahr !== letztesJahr) { letztesJahr = jahr; if (y - yJahr > 16) { html += `<i class="jahr" style="top:${y}px"></i><span class="jahr" style="top:${y}px">${jahr || "?"}</span>`; yJahr = y; yMonat = y + 8; } }
      if (monat !== letzterMonat) { letzterMonat = monat; if (y - yMonat > 13 && y - yJahr > 13) { html += `<i style="top:${y}px"></i><span style="top:${y}px">${MON[Number(monat.slice(5)) - 1] || ""}</span>`; yMonat = y; } }
    });
    lineal.insertAdjacentHTML("afterbegin", html);
  }

  function stand() {
    if (!S.length || buehne.hidden) return;
    const jetzt = Math.max(0, Math.min(S.length - 1, Math.round(rolle.scrollTop / rolle.clientHeight)));
    if (jetzt === aktiv) return;
    rolle.children[aktiv]?.classList.remove("vorn");
    aktiv = jetzt;
    const d = S[aktiv], h = lineal.clientHeight, y = S.length > 1 ? 30 + aktiv / (S.length - 1) * (h - 60) : h / 2;
    for (let i = aktiv - NAH; i <= aktiv + NAH; i++) zeichne(i);
    rolle.children[aktiv].classList.add("vorn");
    zeiger.hidden = false;
    zeiger.style.transform = `translateY(calc(${y}px - 50%))`;
    zeiger.textContent = d.datum ? MON[Number(d.datum.slice(5, 7)) - 1] + " " + d.datum.slice(0, 4) : "ohne Datum";
    lineal.setAttribute("aria-valuetext", tagText(d.datum));
    lineal.setAttribute("aria-valuemax", S.length);
    lineal.setAttribute("aria-valuenow", aktiv + 1);
    // Wer mit den Knöpfen blättert, soll sie nach dem Neuzeichnen nicht verlieren.
    const schritt = angaben.contains(document.activeElement) && document.activeElement.dataset.schritt;
    angabenZeichnen();
    if (schritt) (angaben.querySelector(`[data-schritt="${schritt}"]:not(:disabled)`) || rolle).focus({preventScroll: true});
    achseZeigen();
    ruhig = false;
    abbrechen();
    clearTimeout(stand.t);
    stand.t = setTimeout(() => {
      history.replaceState(null, "", "#d" + d.id);
      ruhig = true;
      schaerfe(aktiv); schaerfe(aktiv + 1); schaerfe(aktiv - 1);
      for (const k of [...gezeichnet]) if (Math.abs(k - aktiv) > FERN) { if (rolle.children[k]) rolle.children[k].innerHTML = ""; gezeichnet.delete(k); }   // weit Entferntes wieder freigeben
    }, 260);
  }

  // Am Handy liegt die Zeitachse über dem Dokument und ist nur beim Blättern zu sehen.
  function achseZeigen() {
    buehne.classList.add("rollt");
    clearTimeout(achseZeigen.t);
    achseZeigen.t = setTimeout(() => buehne.classList.remove("rollt"), 1500);
  }

  function gehe(i, weich = true) {
    i = Math.max(0, Math.min(S.length - 1, i));
    ziel = i; zielBis = Date.now() + 700;       // schnelle Tastenfolgen zählen vom Ziel aus weiter, nicht von der laufenden Bewegung
    for (let k = i - 1; k <= i + 1; k++) zeichne(k);
    // weite Sprünge (Anfang, Ende, Lineal) ohne Fahrt – sonst rauscht alles dazwischen durchs Bild
    rolle.scrollTo({top: i * rolle.clientHeight, behavior: weich && Math.abs(i - Math.max(0, aktiv)) <= 3 ? "smooth" : "auto"});
  }
  const von = () => (Date.now() < zielBis ? ziel : Math.max(0, aktiv));

  function linealZu(e) {
    const r = lineal.getBoundingClientRect(), f = Math.max(0, Math.min(1, (e.clientY - r.top - 30) / (r.height - 60)));
    gehe(Math.round(f * (S.length - 1)), false);
  }
  lineal.addEventListener("pointerdown", (e) => { lineal.setPointerCapture(e.pointerId); linealZu(e); });
  lineal.addEventListener("pointermove", (e) => { if (e.buttons || e.pointerType === "touch") linealZu(e); });

  // ---------- Leser ----------
  function lesen(i) {
    const d = S[i];
    if (!d) return;
    if (navigator.pdfViewerEnabled === false) { window.open(pdf(d), "_blank", "noopener"); return; }   // z. B. am Handy: dort öffnet das System das PDF
    $("#lesertitel").textContent = d.titel;
    $("#leserzeile").textContent = [tagText(d.datum), d.von, d.art, d.seiten > 1 && d.seiten + " Seiten"].filter(Boolean).join(" · ");
    $("#leserladen").href = pdf(d, true);
    $("#leserarchiv").href = archiv ? `${archiv}/documents/${d.id}/details` : "#";
    $("#leserarchiv").hidden = !archiv;
    $("#leserblatt").src = pdf(d) + "#navpanes=0&view=FitH";
    leser.showModal();
  }
  leser.addEventListener("close", () => { $("#leserblatt").src = "about:blank"; rolle.focus({preventScroll: true}); });
  leser.addEventListener("click", (e) => { if (e.target === leser) leser.close(); });
  $("#leserzu").addEventListener("click", () => leser.close());

  // ---------- Bedienung ----------
  document.addEventListener("click", (e) => {
    const l = e.target.closest("[data-lesen]");
    if (l) return lesen(Number(l.dataset.lesen));
    const w = e.target.closest("[data-f]");
    if (w) { e.preventDefault(); return waehle(w.dataset.f, w.dataset.w); }
    const s = e.target.closest("[data-schritt]");
    if (s) return gehe(von() + Number(s.dataset.schritt));
    if (!e.target.closest("#filter, #filterknopf")) filterKlappen(false);
  });
  // Nur in schmalen Fenstern ist der Filter eine Klappe; sonst steht er immer in der Randspalte.
  function filterKlappen(auf) {
    filter.classList.toggle("auf", auf);
    $("#filterknopf").setAttribute("aria-expanded", String(filter.classList.contains("auf")));
  }
  $("#filterknopf").addEventListener("click", () => filterKlappen());

  addEventListener("keydown", (e) => {
    if (leser.open || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target === suche) {
      if (e.key === "Escape") { if (suche.value) { suche.value = ""; suche.dispatchEvent(new Event("input")); } else suche.blur(); }
      if (e.key === "Enter" || e.key === "ArrowDown") { e.preventDefault(); suche.blur(); rolle.focus({preventScroll: true}); }
      return;
    }
    if ((e.key === " " || e.key === "Enter") && e.target.closest("button, a, summary")) return;      // dort lösen sie den Knopf aus
    if (e.key === "/") { e.preventDefault(); suche.focus(); suche.select(); return; }
    if (e.key === "?") { $("#hilfe").hidden = !$("#hilfe").hidden; return; }
    if (e.key === "Escape") { $("#hilfe").hidden = true; filterKlappen(false); return; }
    if (e.key === "f" || e.key === "F") { if (schmal.matches) filterKlappen(); else filter.querySelector(".wahl, summary")?.focus(); return; }
    if (!S.length) return;
    const weiter = {ArrowDown: 1, PageDown: 1, " ": 1, j: 1, ArrowUp: -1, PageUp: -1, k: -1}[e.key];
    if (weiter) { e.preventDefault(); gehe(von() + weiter); }
    else if (e.key === "Home") gehe(0);
    else if (e.key === "End") gehe(S.length - 1);
    else if (e.key === "Enter" || e.key === "o") lesen(Math.max(0, aktiv));
  });

  start();
})();
