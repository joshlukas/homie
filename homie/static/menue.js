// Menü: „Mehr“ und „Neu“ klappen auf; ein Tipp daneben, Escape oder die Wahl eines Punkts klappt sie wieder zu.
const klappen = [...document.querySelectorAll("nav.menue details")];
document.addEventListener("click", (e) => klappen.forEach((d) => { if (!d.contains(e.target) || e.target.closest(".menueblatt a, .menueblatt [data-waehlen]")) d.open = false; }));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") klappen.forEach((d) => (d.open = false)); });
// Passt das Band der Bereiche nicht ganz aufs Handy, steht der offene Bereich trotzdem im Blick.
document.querySelectorAll(".unterband").forEach((b) => { const a = b.querySelector("[aria-current]"); if (a) b.scrollLeft = a.offsetLeft - b.offsetLeft - (b.clientWidth - a.offsetWidth) / 2; });
