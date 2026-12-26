"use strict";
// Lager auf diesem Gerät (IndexedDB) für alles, was noch nicht in Homie liegt. Genutzt von den Seiten (eingang.js) und vom
// Service Worker (sw.js). Ein Eintrag verschwindet hier erst, wenn Homie ihn als gespeichert bestätigt hat.
const EingangLager = {
  oeffnen() {
    return new Promise((ja, nein) => {
      const a = indexedDB.open("homie-eingang", 1);
      a.onupgradeneeded = () => a.result.createObjectStore("warten", {keyPath: "id"});
      a.onsuccess = () => ja(a.result); a.onerror = () => nein(a.error); a.onblocked = () => nein(new Error("gesperrt"));
    });
  },
  // Führt tun(lager) in einer Transaktion aus und meldet erst Erfolg, wenn alles auf dem Gerät liegt.
  async machen(art, tun) {
    const db = await this.oeffnen();
    try {
      return await new Promise((ja, nein) => {
        const t = db.transaction("warten", art, {durability: "strict"}), a = tun(t.objectStore("warten"));
        t.oncomplete = () => ja(a && a.result); t.onerror = t.onabort = () => nein(t.error || new Error("abgebrochen"));
      });
    } finally { db.close(); }
  },
  hinein(liste) { return this.machen("readwrite", (l) => { liste.forEach((e) => l.put(e)); }); },
  // Nur ändern, was noch da ist: Ein anderer Tab kann den Eintrag inzwischen gesendet haben.
  aendern(id, neu) { return this.machen("readwrite", (l) => { const a = l.get(id); a.onsuccess = () => { if (a.result) l.put({...a.result, ...neu}); }; }); },
  weg(id) { return this.machen("readwrite", (l) => { l.delete(id); }); },
  async alle() { return ((await this.machen("readonly", (l) => l.getAll())) || []).sort((a, b) => a.angelegt - b.angelegt); },

  // Warum ließ sich etwas nicht ablegen? Android reicht auch Dateien weiter, die nur in einer Cloud liegen: Ohne Netz sind sie nicht lesbar.
  async grund(fehler, liste) {
    if (fehler && fehler.name === "QuotaExceededError") return "Auf diesem Gerät ist kein Platz dafür.";
    for (const e of liste) {
      try { await new Response(e.inhalt.stream()).body.pipeTo(new WritableStream()); }
      catch (_) { return `„${e.titel}“ lässt sich gerade nicht lesen. Vielleicht liegt die Datei nur in der Cloud und braucht eine Verbindung.`; }
    }
    return "Dieses Gerät konnte es nicht zwischenspeichern" + (fehler && fehler.name ? ` (${fehler.name}).` : ".");
  },

  // crypto.randomUUID gibt es nur über https; getRandomValues überall.
  kennung() {
    const b = crypto.getRandomValues(new Uint8Array(16)); b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
    return [h.slice(0, 8), h.slice(8, 12), h.slice(12, 16), h.slice(16, 20), h.slice(20)].join("-");
  },
  istLink(t) { return /^https?:\/\/\S+$/i.test(t.trim()); },
  text(t, quelle, ziel) {
    return {id: this.kennung(), art: this.istLink(t) ? "link" : "text", name: "", titel: t.trim().split("\n")[0].slice(0, 160), mime: "text/plain", quelle, ziel: ziel || "",
      zeit: 0, inhalt: new Blob([t]), angelegt: Date.now(), versuche: 0, naechster: 0, fehler: "", halt: false};
  },
  datei(d, quelle, ziel) {
    return {id: this.kennung(), art: "datei", name: d.name || "", titel: d.name || "Datei ohne Namen", mime: d.type || "", quelle, ziel: ziel || "",
      zeit: d.lastModified ? Math.floor(d.lastModified / 1000) : 0, inhalt: d, angelegt: Date.now(), versuche: 0, naechster: 0, fehler: "", halt: false};
  },
};
