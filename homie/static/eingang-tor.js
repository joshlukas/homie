"use strict";
// Anmeldeseite: sagt, dass auf diesem Gerät noch etwas auf die Übertragung wartet.
EingangLager.alle().then((l) => {
  if (!l.length) return;
  const p = document.getElementById("torhinweis");
  p.textContent = l.length === 1 ? "Eine Ablage wartet auf diesem Gerät und wird nach dem Anmelden übertragen." : `${l.length} Ablagen warten auf diesem Gerät und werden nach dem Anmelden übertragen.`;
  p.hidden = false;
}).catch(() => {});
