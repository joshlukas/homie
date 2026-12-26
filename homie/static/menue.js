// Menü: „Mehr“ und „Neu“ klappen auf; ein Tipp daneben, Escape, Weitergehen mit Tab oder die Wahl eines Punkts klappt sie wieder zu.
const klappen = [...document.querySelectorAll("nav.menue details")];
document.addEventListener("click", (e) => klappen.forEach((d) => { if (!d.contains(e.target) || e.target.closest(".menueblatt a, .menueblatt [data-waehlen]")) d.open = false; }));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") klappen.forEach((d) => { if (!d.open) return; const drin = d.contains(document.activeElement); d.open = false; if (drin) d.querySelector("summary").focus(); }); });
klappen.forEach((d) => d.addEventListener("focusout", (e) => { if (e.relatedTarget && !d.contains(e.relatedTarget)) d.open = false; }));
addEventListener("blur", () => { if (document.activeElement?.tagName === "IFRAME") klappen.forEach((d) => (d.open = false)); });      // Klick in den Blueprint-Plan
// Eine Rückmeldung („Übernommen.“) gilt einmal: aus der Adresse nehmen, sonst stünde sie nach jedem Neuladen wieder da.
{ const u = new URL(location.href); const alt = u.search; ["meldung", "ok"].forEach((x) => u.searchParams.delete(x)); if (u.search !== alt) history.replaceState(history.state, "", u); }
// Passt das Band der Bereiche nicht ganz aufs Handy, steht der offene Bereich trotzdem im Blick.
document.querySelectorAll(".unterband").forEach((b) => { const a = b.querySelector("[aria-current]"); if (a) b.scrollLeft = a.offsetLeft - b.offsetLeft - (b.clientWidth - a.offsetWidth) / 2; });
