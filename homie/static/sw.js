"use strict";
// Service Worker nur für den Eingang (Scope /eingang). Er nimmt an, was das Handy über „Teilen“ schickt, und legt es zuerst auf dem
// Gerät ab – auch ohne Heimnetz oder Anmeldung. Gesendet wird es danach von der Seite (eingang.js). Er speichert keine Seiten zwischen.
importScripts("/static/eingang-lager.js");
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const seite = (titel, inhalt, status) => new Response(`<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#121428"><title>Homie – Eingang</title><style>:root{color-scheme:dark}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:18px;box-sizing:border-box;background:#121428;color:#eef0ff;font:16px/1.5 system-ui,sans-serif}
main{max-width:460px;width:100%;box-sizing:border-box;padding:28px 22px;border-radius:18px;background:#1c1f3d;border:1px solid rgba(255,255,255,.13);text-align:center}h1{margin:0;font-size:24px;line-height:1.2}p{color:#b3b8dd}
ul{list-style:none;margin:18px 0;padding:12px 14px;border-radius:12px;background:#121428;text-align:left;overflow-wrap:anywhere}a{display:inline-block;margin-top:8px;padding:12px 22px;border-radius:999px;background:#6a5cff;color:#fff;font-weight:600;text-decoration:none}</style></head>
<body><main><h1>${titel}</h1>${inhalt}</main></body></html>`, {status, headers: {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
  "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"}});

async function geteilt(anfrage) {
  try {
    const f = await anfrage.formData(), liste = f.getAll("dateien").filter((d) => typeof d !== "string" && (d.size || d.name)).map((d) => EingangLager.datei(d, "teilen"));
    // Android liefert die Adresse meist im Feld „text“, manchmal zusätzlich in „url“; den Titel nur, wenn er nicht schon darin steht.
    const teile = [];
    for (const n of ["title", "text", "url"]) { const w = f.get(n); if (typeof w === "string" && w.trim() && !teile.some((t) => t.includes(w.trim()))) teile.push(w.trim()); }
    const links = teile.filter((t) => EingangLager.istLink(t));
    if (teile.length && !(liste.length && teile.every((t) => liste.some((d) => d.name === t)))) {
      const eintrag = EingangLager.text(links.length === 1 && teile.length <= 2 && teile[teile.length - 1] === links[0] ? links[0] : teile.join("\n"), "teilen");
      if (eintrag.art === "link" && teile.length === 2) { eintrag.name = teile[0].slice(0, 160); eintrag.titel = eintrag.name; }
      liste.push(eintrag);
    }
    if (!liste.length) return seite("Nichts angekommen", '<p>Die App hat nichts mitgegeben, das sich ablegen lässt.</p><a href="/eingang">Zum Eingang</a>', 200);
    await EingangLager.hinein(liste);
    return Response.redirect("/eingang?geteilt=" + liste.length, 303);
  } catch (_) {
    return seite("Nicht gesichert", '<p>Auf diesem Gerät ließ sich das nicht zwischenspeichern, vielleicht fehlt Platz. Bitte teile es noch einmal.</p><a href="/eingang">Zum Eingang</a>', 200);
  }
}

async function oeffnen(anfrage) {
  const abbruch = new AbortController(), uhr = setTimeout(() => abbruch.abort(), 5000);
  try {
    const r = await fetch(anfrage, {signal: abbruch.signal});
    if (![502, 503, 504].includes(r.status)) return r;
  } catch (_) { /* nicht erreichbar */ } finally { clearTimeout(uhr); }
  const wartet = await EingangLager.alle().catch(() => []);
  return seite(wartet.length ? "Auf dem Handy gesichert, noch nicht in Homie" : "Homie ist nicht erreichbar",
    (wartet.length ? "<ul>" + wartet.slice(-5).map((e) => `<li>${esc(e.titel)}</li>`).join("") + (wartet.length > 5 ? `<li>und ${wartet.length - 5} weitere</li>` : "") + "</ul><p>Öffne Homie wieder, sobald du zu Hause oder im VPN bist, dann wird es übertragen.</p>"
      : "<p>Bist du zu Hause oder im VPN? Teilen geht trotzdem und wird später übertragen.</p>") + '<a href="/eingang">Erneut versuchen</a>', 503);
}

self.addEventListener("fetch", (e) => {
  const pfad = new URL(e.request.url).pathname;
  if (e.request.method === "POST" && pfad === "/eingang/teilen") e.respondWith(geteilt(e.request));
  else if (e.request.method === "GET" && e.request.mode === "navigate" && pfad === "/eingang") e.respondWith(oeffnen(e.request));
});
