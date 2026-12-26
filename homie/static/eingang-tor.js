"use strict";
// Anmeldeseite: sagt, dass auf diesem Gerät noch etwas auf die Übertragung wartet.
const geteilt = new URLSearchParams(location.search).get("geteilt");
(geteilt && EingangLager.inApp() ? EingangLager.freigeben(geteilt) : Promise.resolve()).then(() => EingangLager.alle()).then((l) => {
  if (!l.length) return;
  const p = document.getElementById("torhinweis");
  p.textContent = l.length === 1 ? "Eine Ablage wartet auf diesem Gerät und wird nach dem Anmelden übertragen." : `${l.length} Ablagen warten auf diesem Gerät und werden nach dem Anmelden übertragen.`;
  p.hidden = false;
}).catch(() => {});
