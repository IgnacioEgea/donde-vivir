// Página de metodología: todo el texto sale de i18n/<lang>.json → method
import { CREDITS, CRITERIA, $, getJSON, esc, icon, initialLang, loadLang, dateFormatter } from "./common.js";

let lang = initialLang();
const metaP = getJSON("data/meta.json").catch(() => getJSON("data/meta-demo.json"));
const cpP = getJSON("data/codigos-postales.json").catch(() => ({ fuentes: [] }));

async function render() {
  const [t, meta, cps] = await Promise.all([loadLang(lang), metaP, cpP]);
  const m = t.method, fmtDate = dateFormatter(lang);
  document.title = `${t.methodology} · ${t.title}`;
  $("#lang-toggle").textContent = t.language;
  $("#lang-toggle").setAttribute("aria-label", t.languageName);
  $("#back").href = lang === "en" ? "./?lang=en" : "./";
  $("#about-link").href = lang === "en" ? "sobre.html?lang=en" : "sobre.html";
  $("#steps").innerHTML = m.steps.map((s) => `<section class="step"><h3>${esc(s.h)}</h3><p>${esc(s.p)}</p></section>`).join("");
  $("#thead").innerHTML = m.tableHead.map((h) => `<th scope="col">${esc(h)}</th>`).join("");
  $("#tbody").innerHTML = CRITERIA.map((c) => {
    const [ind, src, better] = m.rows[c];
    return `<tr data-k="${c}"><th scope="row"><span class="k-icon k-icon--sm">${icon(c, 14)}</span> ${esc(t.criteria[c].name)}</th><td>${esc(ind)}</td><td>${esc(src)}</td><td>${esc(better)}</td></tr>`;
  }).join("");
  $("#limits").innerHTML = m.limits.map((l) => `<li>${esc(l)}</li>`).join("");
  $("#sources").innerHTML = [...(meta.fuentes || []), ...cps.fuentes.map((s) => ({ ...s, descargado: cps.generado }))].map((s) => `<li>
      <a href="${esc(s.ficha)}" target="_blank" rel="noopener">${esc(s.titulo)}</a>
      <small>${esc(s.licencia || "")}${s.descargado ? ` · ${esc(m.downloaded.replace("{d}", fmtDate(s.descargado)))}` : ""}</small></li>`).join("");
  $("#credits").innerHTML = CREDITS;
  $("#updated").textContent = meta.generado ? t.updated.replace("{d}", fmtDate(meta.generado)) : "";
}

$("#lang-toggle").onclick = () => { lang = lang === "es" ? "en" : "es"; render(); };
render();
