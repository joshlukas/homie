"use strict";
// Eingang, auf jeder Seite mit Menü: nimmt gezogene Dateien an und sendet, was auf diesem Gerät wartet. Gesendet wird nur,
// solange Homie offen ist. Die Seite „Eingang“ selbst zeichnet eingang-seite.js.
const Eingang = (() => {
  const quelle = document.getElementById("eingangskript"), csrf = quelle.dataset.csrf, HIER = location.pathname === "/eingang";
  const hoerer = [], laufend = new Map();       // id → Anteil in Prozent
  let sperre = "", wecker = 0, sendet = false, nochmal = false;
  const melden = (was, id) => hoerer.forEach((h) => h(was, id));
  const melde = (text, art) => {
    const m = document.getElementById("eingangmeldung");
    if (!m || HIER) return;
    m.textContent = text; m.className = "eingangmeldung" + (art ? " " + art : ""); m.hidden = false;
    clearTimeout(melde.uhr); if (art === "gut") melde.uhr = setTimeout(() => { m.hidden = true; }, 6000);
  };

  async function pruefsumme(blob) {
    if (!(self.crypto && crypto.subtle) || blob.size > 50 * 1024 * 1024) return "";
    return [...new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer()))].map((x) => x.toString(16).padStart(2, "0")).join("");
  }

  // XMLHttpRequest statt fetch, weil nur so der Fortschritt beim Senden zu sehen ist.
  function uebertragen(e, sha) {
    return new Promise((fertig) => {
      const x = new XMLHttpRequest(); let uhr = 0, ganz = false;
      const wache = () => { clearTimeout(uhr); uhr = setTimeout(() => x.abort(), ganz ? 150000 : 60000); };
      x.open("POST", "/api/eingang"); x.responseType = "json";
      const kopf = {"Content-Type": "application/octet-stream", "X-Homie-CSRF": csrf, "X-Eingang-Id": e.id, "X-Eingang-Art": e.art, "X-Eingang-Quelle": e.quelle,
        "X-Eingang-Name": encodeURIComponent([...(e.name || "")].slice(-200).join("").replace(/[\ud800-\udfff]/gu, "")),
        "X-Eingang-Mime": (e.mime || "").replace(/[^\x21-\x7e]/g, ""), "X-Eingang-Groesse": String(e.inhalt.size), "X-Eingang-Sha256": sha, "X-Eingang-Ziel": e.ziel || "", "X-Eingang-Zeit": String(e.zeit || 0)};
      for (const [k, w] of Object.entries(kopf)) if (w) x.setRequestHeader(k, w);
      x.upload.onprogress = (p) => { wache(); if (p.lengthComputable) { laufend.set(e.id, Math.floor(100 * p.loaded / p.total)); melden("anteil", e.id); } };
      x.upload.onload = () => { ganz = true; wache(); };
      x.onloadend = () => { clearTimeout(uhr); fertig({status: x.status, antwort: x.response || {}}); };
      wache(); x.send(e.inhalt);
    });
  }

  async function einen(e) {
    laufend.set(e.id, 0); melden("beginnt", e.id);
    let r, lesbar = true;
    try { r = await uebertragen(e, await pruefsumme(e.inhalt)); } catch (_) { lesbar = false; r = {status: 0, antwort: {}}; }
    laufend.delete(e.id);
    const text = r.antwort.fehler || "", s = r.status;
    if (s === 200 && r.antwort.ok) { await EingangLager.weg(e.id); melden("gespeichert", e.id); return true; }
    if (s === 401 || s === 403) { sperre = s === 401 ? "anmelden" : "neuladen"; return false; }
    const versuche = e.versuche + 1;
    // Daran ändert ein neuer Versuch nichts: anhalten und den Menschen fragen. Alles andere (kein Netz, Server voll oder beschäftigt) später noch einmal.
    const halt = !lesbar || [400, 409, 413].includes(s) || (s === 422 && versuche >= 3);
    const pause = [5, 15, 60, 300, 900][Math.min(versuche - 1, 4)] * 1000;
    await EingangLager.aendern(e.id, {versuche, halt, naechster: Date.now() + pause,
      fehler: !lesbar ? "Die Datei lässt sich auf diesem Gerät nicht mehr lesen." : text || (s ? "Homie antwortet mit Fehler " + s + "." : "Homie ist gerade nicht erreichbar.")}).then(() => true, () => false);
    melden("fehler", e.id);
    return false;
  }

  async function runde() {
    let gut = 0;
    const versucht = new Set();
    for (;;) {
      const e = sperre ? null : (await EingangLager.alle()).find((x) => x.frei && !x.halt && x.naechster <= Date.now() && !versucht.has(x.id));
      if (!e) break;
      versucht.add(e.id);
      try { if (await einen(e)) gut++; } catch (_) { laufend.delete(e.id); }      // ein Eintrag darf die anderen nicht aufhalten
    }
    const rest = await EingangLager.alle(), offen = rest.filter((x) => x.frei && !x.halt), jetzt = Date.now();
    clearTimeout(wecker);
    // Ließ sich der Fehlversuch nicht vermerken, trotzdem nicht sofort wieder von vorn anfangen.
    if (offen.length && !sperre) wecker = setTimeout(senden, Math.max(1000, Math.min(...offen.map((x) => (versucht.has(x.id) && x.naechster <= jetzt ? jetzt + 60000 : x.naechster))) - jetzt));
    if (sperre && rest.length) melde(sperre === "anmelden" ? "Zum Übertragen bitte neu anmelden. Alles bleibt auf diesem Gerät." : "Zum Übertragen bitte die Seite neu laden. Alles bleibt auf diesem Gerät.", "schlecht");
    else if (rest.some((x) => !x.frei)) melde("Geteiltes wartet auf deine Bestätigung: siehe Eingang.", "schlecht");
    else if (rest.some((x) => x.halt)) melde("Eine Ablage braucht dich: siehe Eingang.", "schlecht");
    else if (offen.length) melde(offen.length === 1 ? "Noch nicht in Homie, wird später übertragen." : `${offen.length} Ablagen noch nicht in Homie, werden später übertragen.`);
    else if (gut) melde(gut === 1 ? "Im Eingang gespeichert." : `${gut} Ablagen im Eingang gespeichert.`, "gut");
    else { const m = document.getElementById("eingangmeldung"); if (m && m.className === "eingangmeldung") m.hidden = true; }      // ein anderer Tab hat es erledigt
    melden("ruhe");
  }

  // Nur ein Tab sendet. Wo es keine Sperren gibt (http), kann es doppelt laufen – der Server erkennt dieselbe Kennung.
  async function senden() {
    if (sendet) { nochmal = true; return; }
    sendet = true;
    try {
      do {
        nochmal = false;
        if (navigator.locks) await navigator.locks.request("homie-eingang", {ifAvailable: true}, async (s) => {
          if (s) await runde(); else { clearTimeout(wecker); wecker = setTimeout(senden, 5000); melden("ruhe"); }
        });
        else await runde();
      } while (nochmal);
    } catch (_) { melden("ruhe"); } finally { sendet = false; }
  }

  async function ablegen(eintraege) {
    try { await EingangLager.hinein(eintraege); } catch (f) {
      const text = "Nicht gesichert: " + await EingangLager.grund(f, eintraege);
      melde(text, "schlecht");
      throw new Error(text);
    }
    if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
    melden("neu"); melde("Wird übertragen …"); senden();
  }

  // ---------- Dateien auf die Seite ziehen ----------
  const mitDateien = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  let tiefe = 0, flaeche = null;
  const zeigen = (an) => {
    if (an && !flaeche) { flaeche = document.createElement("div"); flaeche.className = "eingangflaeche"; flaeche.innerHTML = "<div><b>Hier loslassen</b><span>Dateien landen im Eingang</span></div>"; document.body.append(flaeche); }
    if (!an && flaeche) { flaeche.remove(); flaeche = null; }
  };
  addEventListener("dragenter", (e) => { if (mitDateien(e)) { e.preventDefault(); tiefe++; zeigen(true); } });
  addEventListener("dragover", (e) => { if (mitDateien(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } });
  addEventListener("dragleave", (e) => { if (mitDateien(e) && --tiefe <= 0) { tiefe = 0; zeigen(false); } });
  let annehmen = (dateien) => ablegen(dateien.map((d) => EingangLager.datei(d, "ziehen"))).catch(() => {});
  addEventListener("drop", (e) => {
    if (!mitDateien(e)) return;
    e.preventDefault(); tiefe = 0; zeigen(false);
    // Ordner liefert der Browser als leere „Datei“; die lassen sich so nicht ablegen.
    const ordner = new Set([...e.dataTransfer.items].map((i) => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter((x) => x && x.isDirectory).map((x) => x.name));
    const dateien = [...e.dataTransfer.files].filter((d) => !ordner.has(d.name));
    if (ordner.size) { melde("Ordner gehen nicht, bitte als ZIP ablegen.", "schlecht"); melden("ordner"); }
    if (dateien.length) annehmen(dateien);
  });

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/static/sw.js", {scope: "/eingang"}).catch(() => {});
  addEventListener("online", async () => { await freigeben(); senden(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) senden(); });
  async function freigeben(id) {
    for (const e of await EingangLager.alle().catch(() => [])) if (id ? e.id === id : !e.halt) await EingangLager.aendern(e.id, {naechster: 0, halt: false});
  }
  senden();
  return {ablegen, senden, freigeben, csrf, laufend, hoeren: (h) => hoerer.push(h), gezogen: (f) => { annehmen = f; }, get sperre() { return sperre; }};
})();
