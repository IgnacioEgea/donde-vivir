// Utilidades compartidas por el mapa (app.js) y la página de metodología (metodo.js)

export const CRITERIA = ["alquiler", "aire", "transporte", "ruido", "verde", "servicios"];
export const GITHUB = "https://github.com/IgnacioEgea/donde-vivir";

export const $ = (s, root = document) => root.querySelector(s);

export function localGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
export function localSet(k, v) { try { localStorage.setItem(k, v); } catch { /* sin almacenamiento */ } }

export async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

// Idioma: ?lang= en la URL > preferencia guardada > español
export function initialLang() {
  const q = new URLSearchParams(location.search).get("lang");
  if (q === "es" || q === "en") return q;
  return localGet("lang") === "en" ? "en" : "es";
}

export async function loadLang(lang) {
  const t = await getJSON(`i18n/${lang}.json`);
  document.documentElement.lang = lang;
  localSet("lang", lang);
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const v = el.dataset.i18n.split(".").reduce((o, k) => o?.[k], t);
    if (typeof v === "string") el.textContent = v;
  });
  return t;
}

export function numberFormatter(lang) {
  const loc = lang === "es" ? "es-ES" : "en-GB";
  return (v, d = 1) => v == null || Number.isNaN(v) ? "–"
    : Number(v).toLocaleString(loc, { maximumFractionDigits: d, minimumFractionDigits: 0 });
}

export function dateFormatter(lang) {
  const loc = lang === "es" ? "es-ES" : "en-GB";
  return (iso) => iso ? new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString(loc, { day: "numeric", month: "long", year: "numeric" }) : "";
}
