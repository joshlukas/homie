"use strict";
// Service Worker nur für den Eingang (Scope /eingang). Er nimmt an, was das Handy über „Teilen“ schickt, und legt es zuerst auf dem
// Gerät ab – auch ohne Heimnetz oder Anmeldung. Gesendet wird es danach von der Seite (eingang.js). Er speichert keine Seiten zwischen.
importScripts("/static/eingang-lager.js");
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const seite = (titel, inhalt, status, skript = "", marke = "") => new Response(`<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Homie – Eingang</title><style>:root{color-scheme:light dark;--b:#f5f2ec;--f:#fffefb;--t:#2a2b2e;--l:#5a5853;--r:rgba(42,43,46,.14)}@media(prefers-color-scheme:dark){:root{--b:#2a2b2e;--f:#34363a;--t:#f3efe7;--l:#cbc6bc;--r:rgba(243,239,231,.15)}}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:18px;box-sizing:border-box;background:linear-gradient(90deg,#e5484d 0 16.667%,#f76b15 0 33.333%,#ffc53d 0 50%,#30a46c 0 66.667%,#0090ff 0 83.333%,#8e4ec6 0) top/100% 4px no-repeat var(--b);color:var(--t);font:16px/1.5 system-ui,sans-serif}
main{max-width:460px;width:100%;box-sizing:border-box;padding:28px 22px;border-radius:14px;background:var(--f);border:1px solid var(--r);text-align:center}h1{margin:0;font-size:24px;line-height:1.2}p{color:var(--l)}
ul{list-style:none;margin:18px 0;padding:12px 14px;border-radius:10px;background:var(--b);text-align:left;overflow-wrap:anywhere}a{display:inline-block;margin-top:8px;padding:12px 22px;border-radius:999px;background:var(--t);color:var(--b);font-weight:600;text-decoration:none}</style></head>
<body><main><h1>${titel}</h1>${inhalt}</main>${skript ? `<script nonce="${marke}">${skript}</script>` : ""}</body></html>`, {status, headers: {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
  "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'" + (marke ? `; script-src 'nonce-${marke}'` : "")}});

async function geteilt(anfrage) {
  let liste = [];
  try {
    const f = await anfrage.formData();
    liste = f.getAll("dateien").filter((d) => typeof d !== "string" && (d.size || d.name)).map((d) => EingangLager.datei(d, "teilen"));
    // Android liefert die Adresse meist im Feld „text“, manchmal zusätzlich in „url“. Als Link gilt nur, was außer der Adresse höchstens
    // einen kurzen Seitentitel mitbringt; alles andere bleibt vollständig als Text erhalten.
    const feld = (n) => { const w = f.get(n); return typeof w === "string" ? w.trim() : ""; }, titel = feld("title"), rest = [];
    for (const w of [feld("text"), feld("url")]) if (w && !rest.some((r) => r.includes(w))) rest.push(w);
    const nurName = liste.length && !rest.length && liste.some((d) => d.name === titel);
    if (rest.length === 1 && EingangLager.istLink(rest[0]) && titel.length <= 160) {
      const e = EingangLager.text(rest[0], "teilen");
      if (titel && titel !== rest[0]) { e.name = titel; e.titel = titel; }
      liste.push(e);
    } else if ((titel || rest.length) && !nurName) liste.push(EingangLager.text((titel && !rest.some((r) => r.includes(titel)) ? [titel, ...rest] : rest).join("\n"), "teilen"));
    if (!liste.length) return seite("Nichts angekommen", '<p>Die App hat nichts mitgegeben, das sich ablegen lässt.</p><a href="/eingang">Zum Eingang</a>', 200);
    // Jede fremde Webseite kann ein Formular hierher schicken. Gesendet wird deshalb erst, wenn die installierte App das bestätigt
    // (die Marke „stapel“ kennt nur die Seite, auf die es jetzt weitergeht) oder der Mensch im Eingang zustimmt.
    const stapel = EingangLager.kennung();
    liste.forEach((e) => { e.stapel = stapel; });
    await EingangLager.hinein(liste, false);
    return Response.redirect("/eingang?geteilt=" + stapel, 303);
  } catch (f) {
    return seite("Nicht gesichert", `<p>${esc(await EingangLager.grund(f, liste))}</p>` + '<p>Bitte teile es noch einmal.</p><a href="/eingang">Zum Eingang</a>', 200);
  }
}

async function oeffnen(anfrage) {
  const abbruch = new AbortController(), uhr = setTimeout(() => abbruch.abort(), 5000);
  try {
    const r = await fetch(anfrage, {signal: abbruch.signal});
    if (![502, 503, 504].includes(r.status)) return r;
  } catch (_) { /* nicht erreichbar */ } finally { clearTimeout(uhr); }
  const wartet = await EingangLager.alle().catch(() => []), stapel = new URL(anfrage.url).searchParams.get("geteilt") || "";
  const skript = /^[0-9a-f-]{36}$/.test(stapel) ? `if (matchMedia("(display-mode: standalone)").matches && navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage({frei: "${stapel}"})` : "";
  return seite(wartet.length ? "Auf dem Handy gesichert, noch nicht in Homie" : "Homie ist nicht erreichbar",
    (wartet.length ? "<ul>" + wartet.slice(-5).map((e) => `<li>${esc(e.titel)}</li>`).join("") + (wartet.length > 5 ? `<li>und ${wartet.length - 5} weitere</li>` : "") + "</ul><p>Öffne Homie wieder, sobald du zu Hause oder im VPN bist, dann wird es übertragen.</p>"
      : "<p>Bist du zu Hause oder im VPN? Teilen geht trotzdem und wird später übertragen.</p>") + '<a href="/eingang">Erneut versuchen</a>', 503, skript, skript && EingangLager.kennung());
}

self.addEventListener("message", (e) => { if (e.data && typeof e.data.frei === "string") e.waitUntil(EingangLager.freigeben(e.data.frei)); });
self.addEventListener("fetch", (e) => {
  const pfad = new URL(e.request.url).pathname;
  if (e.request.method === "POST" && pfad === "/eingang/teilen") e.respondWith(geteilt(e.request));
  else if (e.request.method === "GET" && e.request.mode === "navigate" && pfad === "/eingang") e.respondWith(oeffnen(e.request));
});
