"use strict";
// Blueprint: Der Abschnitt des eigenen Plans steht in einem abgeschotteten Rahmen. Hier bekommt der Rahmen die Höhe seines Inhalts –
// auch wenn darin etwas auf- oder zugeklappt wird –, damit die Seite nur eine Bildlaufleiste hat.
const rahmen = document.querySelector("iframe.planteil");
function anpassen() {
  const inhalt = rahmen.contentDocument && rahmen.contentDocument.body;
  if (!inhalt || !inhalt.firstElementChild) return;
  const hoehe = () => { rahmen.style.height = Math.ceil(inhalt.getBoundingClientRect().height) + "px"; };
  new ResizeObserver(hoehe).observe(inhalt);
  hoehe();
  // Ein Sprung innerhalb des Abschnitts („#teil“) bewegt nur den Rahmen, der selbst nicht rollt. Also rollt die Seite zum Ziel.
  let sprung = rahmen.contentWindow.location.hash;
  setInterval(() => {
    const jetzt = rahmen.contentWindow.location.hash;
    if (jetzt === sprung) return;
    sprung = jetzt;
    const ziel = jetzt && rahmen.contentDocument.getElementById(jetzt.slice(1));
    if (!ziel) return;
    const oben = rahmen.getBoundingClientRect().top + ziel.getBoundingClientRect().top;
    if (oben < 80 || oben + ziel.offsetHeight > innerHeight - 90) scrollTo({top: scrollY + oben - innerHeight / 2, behavior: "smooth"});
  }, 200);
}
rahmen.addEventListener("load", anpassen);
if (rahmen.contentDocument && rahmen.contentDocument.readyState === "complete") anpassen();
