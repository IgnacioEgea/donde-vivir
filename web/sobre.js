// Página «Sobre el proyecto» (caso de estudio): el texto sale de i18n/<lang>.json → about
import { $, GITHUB, getJSON, esc, initialLang, loadLang } from "./common.js";

let lang = initialLang();
const metaP = getJSON("data/meta.json").catch(() => ({ fuentes: [] }));

async function render() {
  const [t, meta] = await Promise.all([loadLang(lang), metaP]);
  const a = t.about, q = lang === "en" ? "?lang=en" : "";
  document.title = `${a.nav} · ${t.title}`;
  $("#lang-toggle").textContent = t.language;
  $("#lang-toggle").setAttribute("aria-label", t.languageName);
  $("#back").href = `./${q}`;
  $("#hero").href = `./${q}`;
  $("#hero img").alt = t.mapLabel;
  // El número de fuentes sale de los datos, no del texto
  const stats = a.stats.map(([n, l], i) => [i === 2 && meta.fuentes?.length ? meta.fuentes.length : n, l]);
  $("#stats").innerHTML = stats.map(([n, l]) => `<div><dt>${esc(l)}</dt><dd>${esc(n)}</dd></div>`).join("");
  $("#problem").innerHTML = a.problem.map((p) => `<p>${esc(p)}</p>`).join("");
  $("#process").innerHTML = a.process.map((s) => `<section class="step"><h3>${esc(s.h)}</h3><p>${esc(s.p)}</p></section>`).join("");
  const pairs = (xs) => xs.map(([h, p]) => `<section><h3>${esc(h)}</h3><p>${esc(p)}</p></section>`).join("");
  $("#decisions").innerHTML = pairs(a.decisions);
  $("#challenges").innerHTML = pairs(a.challenges);
  $("#next").innerHTML = a.next.map((x) => `<li>${esc(x)}</li>`).join("");
  $("#stack").innerHTML = a.stack.map((x) => `<li>${esc(x)}</li>`).join("");
  const L = a.links;
  $("#links").innerHTML = [
    [`./${q}`, L.map, true], [`metodologia.html${q}`, L.method], [`${GITHUB}/blob/main/notebooks/01_eda_barrios.ipynb`, L.notebook], [GITHUB, L.code],
  ].map(([href, txt, primary]) => `<a class="btn ${primary ? "btn--primary" : ""}" href="${esc(href)}"${href.startsWith("http") ? ' target="_blank" rel="noopener"' : ""}>${esc(txt)}</a>`).join("");
}

$("#lang-toggle").onclick = () => { lang = lang === "es" ? "en" : "es"; render(); };
render();
