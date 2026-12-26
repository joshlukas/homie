"use strict";
// Knopf „Kontoauszug hochladen“ auf der Seite Geld: CSV oder Excel geht in die Finanzauswertung. Homie behält nichts.
document.querySelectorAll("input[data-hochladen]").forEach((feld) => {
  const stand = document.getElementById(feld.dataset.meldung), csrf = feld.dataset.csrf;
  const melde = (text, art) => { stand.textContent = text; stand.className = (stand.dataset.klasse || "") + (art ? " " + art : ""); stand.hidden = false; };
  async function abgeben(datei) {
    if (!/\.(csv|xlsx)$/i.test(datei.name || "") && !/csv|spreadsheet|excel/.test(datei.type)) return melde("„" + (datei.name || "Datei") + "“: Angenommen werden Kontoauszüge als CSV oder Excel. Alles andere gehört in den Eingang.", "schlecht");
    melde("Lese den Kontoauszug ein …");
    try {
      const r = await fetch("/m/finanzen/import", {method: "POST", body: datei, signal: AbortSignal.timeout(90000), headers: {"Content-Type": "application/octet-stream", "X-Homie-CSRF": csrf}});
      const j = await r.json().catch(() => null);
      if (!j) return melde("Bitte in Homie neu anmelden und noch einmal versuchen.", "schlecht");
      if (!r.ok || !j.ok) return melde(j.fehler || ("Antwort " + r.status), "schlecht");
      melde(`${j.konto || "Konto"}: ${j.zeilen} Umsätze gelesen, ${j.neu} davon neu. Die Seite lädt gleich neu.`, "gut");
      setTimeout(() => location.reload(), 2500);
    } catch (_) { melde("Keine Verbindung zum Heimnetz – bitte noch einmal versuchen.", "schlecht"); }
  }
  feld.parentElement.querySelectorAll("[data-waehlen]").forEach((knopf) => knopf.addEventListener("click", () => {
    feld.accept = ".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"; feld.value = ""; feld.click();
  }));
  feld.addEventListener("change", async () => { for (const d of feld.files) await abgeben(d); feld.value = ""; });
});
