// Analítica privada y sin cookies (GoatCounter).
// Cuenta visitas y qué funciones se usan, sin tocar app.js: escucha clics en el documento
// y observa la ficha. El panel solo lo ve el dueño de la cuenta de GoatCounter.
//
//  · Solo cuenta en la web publicada (PROD_HOST). En local y en las vistas previas de Vercel
//    los eventos se escriben en la consola (console.debug) y no se envían.
//  · Para que tus visitas no cuenten, abre la web una vez con ?yo=1 (se guarda en este
//    navegador). Con ?yo=0 vuelves a contar.

const GC_CODE = "dondevivir";                 // https://<GC_CODE>.goatcounter.com
const PROD_HOST = "donde-vivir.vercel.app";

// ------------------------------------------------------------------ envío
const params = new URLSearchParams(location.search);
try {
  if (params.get("yo") === "1") localStorage.setItem("skipgc", "t");
  if (params.get("yo") === "0") localStorage.removeItem("skipgc");
} catch { /* sin almacenamiento */ }
const skip = (() => { try { return localStorage.getItem("skipgc") === "t"; } catch { return false; } })();
const live = location.hostname === PROD_HOST && !skip;

const queue = [];
let loaded = false;
if (live) {
  const s = document.createElement("script");
  s.async = true;
  s.src = "https://gc.zgo.at/count.js";
  s.dataset.goatcounter = `https://${GC_CODE}.goatcounter.com/count`;
  s.onload = () => { loaded = true; queue.splice(0).forEach(send); };
  document.head.appendChild(s);
}

function send(e) { window.goatcounter?.count?.({ path: e.path, title: e.title, event: true }); }

const slug = (s) => String(s).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()
  .replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

/** Registra un evento. path: "grupo/detalle" (sin "/" al principio). */
export function track(path, title = path) {
  if (!path) return;
  const e = { path, title };
  if (!live) { console.debug("[analytics]", path, title === path ? "" : title); return; }
  loaded ? send(e) : queue.push(e);
}

// ------------------------------------------------------------------ eventos de la página
const page = location.pathname.replace(/\/$/, "/index.html").split("/").pop() || "index.html";
const once = new Set();
const first = (path, title) => { if (!once.has(path)) { once.add(path); track(path, title); } };

// Primera interacción de la visita: visitas con interacción / visitas = tasa de interacción
const interacted = () => first("interaccion", "Visita con interacción");

// Cómo llega: con un enlace compartido (barrio abierto o comparador) o con pesos guardados en la URL
{
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("b") || h.get("c")) first("llegada/enlace-compartido", "Llega con un enlace compartido");
  else if (h.get("w")) first("llegada/enlace-con-pesos", "Llega con pesos en la URL");
}
if (matchMedia("(prefers-color-scheme: dark)").matches) first("tema/oscuro", "Visita en modo oscuro");
if (params.get("lang") === "en" || (() => { try { return localStorage.getItem("lang") === "en"; } catch { return false; } })()) first("idioma-inicial/en", "Llega en inglés");

const LEVEL = ["nada", "poco", "bastante", "mucho"];

document.addEventListener("click", (e) => {
  const el = e.target instanceof Element ? e.target : null;
  if (!el) return;
  let b;
  if ((b = el.closest("#weights button[data-c]"))) {
    track(`peso/${b.dataset.c}/${LEVEL[b.dataset.v] ?? b.dataset.v}`, `Peso: ${b.dataset.c} → ${LEVEL[b.dataset.v] ?? b.dataset.v}`);
  } else if ((b = el.closest("#profiles button[data-p]"))) {
    track(`perfil/${b.dataset.p}`, `Perfil: ${b.textContent.trim()}`);
  } else if ((b = el.closest("#top5 button[data-id]"))) {
    track("top5/clic", "Abre un barrio del top 5");
  } else if ((b = el.closest("#views button[data-v]"))) {
    track(`vista/${b.dataset.v}`, `Vista del mapa: ${b.textContent.trim()}`);
  } else if ((b = el.closest("#scatter [data-id]"))) {
    track("dispersion/clic", "Abre un barrio desde la dispersión");
  } else if (el.closest("#card-compare")) {
    const adding = el.closest("#card-compare").classList.contains("btn--primary");
    track(adding ? "comparador/anadir" : "comparador/quitar", adding ? "Añade al comparador" : "Quita del comparador");
  } else if (el.closest("#card-share")) {
    track("compartir", "Copia el enlace para compartir");
  } else if (el.closest("#card-close")) {
    track("ficha/cerrar", "Cierra la ficha");
  } else if (el.closest("#card-tipo")) {
    track("ficha/tipo", "Pulsa el tipo de barrio (k-means)");
  } else if (el.closest("#card [data-open]")) {
    track("ficha/parecidos", "Abre un barrio parecido");
  } else if (el.closest("#compare [data-remove]")) {
    track("comparador/quitar", "Quita del comparador");
  } else if (el.closest("#compare [data-open]")) {
    track("comparador/abrir-ficha", "Abre una ficha desde el comparador");
  } else if (el.closest("#compare-clear")) {
    track("comparador/vaciar", "Vacía el comparador");
  } else if (el.closest("#lang-toggle")) {
    track(`idioma/${document.documentElement.lang === "es" ? "en" : "es"}`, "Cambia de idioma");
  } else if ((b = el.closest("a[href]"))) {
    const href = b.getAttribute("href");
    if (/github\.com/.test(href)) track(`enlace/github/${page}`, "Abre el código en GitHub");
    else if (/metodologia\.html/.test(href)) track(`enlace/metodologia/${page}`, "Abre la metodología");
    else if (/sobre\.html/.test(href)) track(`enlace/sobre/${page}`, "Abre «Sobre el proyecto»");
    else if (/^https?:/.test(href)) track(`enlace/externo/${slug(new URL(href).hostname)}`, `Enlace externo: ${href}`);
    return; // abrir un enlace no cuenta como interacción con el mapa
  } else if (el.closest(".maplibregl-canvas")) {
    // los clics en el mapa se cuentan al abrirse la ficha (ver abajo)
  } else return;
  interacted();
}, true);

// Pesos con el teclado (flechas izquierda/derecha)
document.addEventListener("keydown", (e) => {
  const el = e.target instanceof Element ? e.target : null;
  const b = el?.closest("#weights button[data-c]");
  if (b && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
    const v = Math.min(3, Math.max(0, Number(b.dataset.v) + (e.key === "ArrowRight" ? 1 : -1)));
    track(`peso/${b.dataset.c}/${LEVEL[v]}`, `Peso: ${b.dataset.c} → ${LEVEL[v]}`);
    interacted();
  }
  // Buscador: Enter sobre una sugerencia
  if (el?.id === "search" && e.key === "Enter" && !document.getElementById("search-list")?.hidden
      && el.getAttribute("aria-activedescendant")) { track("buscador/elegir", "Elige un barrio en el buscador"); interacted(); }
}, true);

// Buscador: clic en una sugerencia (la web usa mousedown)
document.addEventListener("mousedown", (e) => {
  if (e.target instanceof Element && e.target.closest("#search-list li[data-id]")) {
    track("buscador/elegir", "Elige un barrio en el buscador"); interacted();
  }
}, true);

// Buscador: escribe algo (una vez por visita)
document.addEventListener("input", (e) => {
  if (e.target?.id === "search" && e.target.value.trim()) first("buscador/escribe", "Escribe en el buscador");
  if (e.target?.id === "scatter-x") { track(`dispersion/eje/${e.target.value}`, `Dispersión: eje ${e.target.value}`); interacted(); }
}, true);

// Ficha abierta: cuenta cada barrio que se abre, venga del mapa, del top 5, del buscador…
const card = document.getElementById("card");
if (card) {
  let last = null;
  new MutationObserver(() => {
    if (card.hidden) { last = null; return; }
    const name = card.querySelector("h2")?.textContent.trim();
    if (!name || name === last) return;
    last = name;
    track("ficha/abrir", "Abre una ficha");
    track(`barrio/${slug(name)}`, `Barrio: ${name}`);
  }).observe(card, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
}

// Comparador: cuántos barrios se llegan a comparar a la vez (2, 3…)
const compare = document.getElementById("compare-body");
if (compare) {
  let max = 0;
  new MutationObserver(() => {
    const n = compare.querySelectorAll("[data-remove]").length;
    if (n > max) { max = n; if (n >= 2) first(`comparador/compara-${n}`, `Compara ${n} barrios`); }
  }).observe(compare, { childList: true, subtree: true });
}
