"use strict";
// Service Worker für die Einkaufsliste: Im Laden ohne Empfang öffnet sich die zuletzt geladene Seite. Wer dort Homie über das App-Symbol
// startet, käme sonst nur auf eine Fehlerseite; „Heute“ führt deshalb ohne Verbindung ebenfalls zur Einkaufsliste. Alles andere lässt er
// unberührt, und unter /eingang gilt weiter der eigene Worker (sw.js).
// Aufgehoben werden nur ihr Gerüst, ihre Skripte und ihre Gestaltung. Die Einträge und noch nicht übertragene Häkchen merkt sich einkauf.js.
const FACH = "homie-einkauf", SEITE = "/m/einkauf", START = ["/", "/m/tag"], GEDULD = 4000;

async function aufheben(antwort) {
  if (!antwort.ok || antwort.type !== "basic" || antwort.redirected || !(antwort.headers.get("Content-Type") || "").includes("text/html")) return;
  const html = await antwort.clone().text(), fach = await caches.open(FACH);
  // Alle Skripte und Gestaltungsdateien tragen eine Fassung (?v=…): Was dazu im Fach liegt, passt immer genau zu dieser Seite.
  const teile = [...new Set([...html.matchAll(/(?:src|href)="(\/static\/[^"]+\?v=[^"]+)"/g)].map((t) => t[1]))];
  for (const t of teile) if (!await fach.match(t)) await fach.add(t);
  await fach.put(SEITE, antwort);
  for (const a of await fach.keys()) { const u = new URL(a.url); if (u.pathname !== SEITE && !teile.includes(u.pathname + u.search)) await fach.delete(a); }
}

self.addEventListener("install", (e) => { self.skipWaiting(); e.waitUntil(fetch(SEITE, {cache: "no-store"}).then(aufheben).catch(() => {})); });
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

async function oeffnen(e) {
  const netz = fetch(e.request).then((r) => ([502, 503, 504].includes(r.status) ? Promise.reject(new Error("Stand " + r.status)) : r));
  e.waitUntil(netz.then((r) => aufheben(r.clone())).catch(() => {}));
  const alt = await caches.match(SEITE);
  if (!alt) return netz.catch(() => fetch(e.request));
  return Promise.race([netz.catch(() => alt), new Promise((j) => setTimeout(j, GEDULD, alt))]);
}

async function starten(e) {
  const netz = fetch(e.request);
  if (!await caches.match(SEITE)) return netz;
  const weiter = () => Response.redirect(SEITE, 302);
  if (new URL(e.request.url).pathname !== "/") return netz.catch(weiter);      // nur der Start gibt nach einer Weile auf: So bleibt „Heute“ auch bei sehr langsamer Verbindung erreichbar
  return Promise.race([netz.catch(weiter), new Promise((j) => setTimeout(() => j(weiter()), GEDULD + 2000))]);
}

self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (e.request.mode === "navigate" && u.pathname === SEITE) e.respondWith(oeffnen(e));
  else if (e.request.mode === "navigate" && START.includes(u.pathname)) e.respondWith(starten(e));
  else if (u.pathname.startsWith("/static/") && u.searchParams.has("v")) e.respondWith(caches.match(e.request).then((r) => r || fetch(e.request)));
});
