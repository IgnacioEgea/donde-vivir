// ¿Dónde vivir? · mapa de barrios de Madrid
// Sin dependencias de build: MapLibre se carga desde CDN en index.html.

const CRITERIA = ["alquiler", "aire", "transporte", "ruido", "verde", "servicios"];
// true = "más alto es mejor" (para colorear la diferencia con la media)
const HIGHER_IS_BETTER = { alquiler: false, aire: false, transporte: true, ruido: false, verde: true, servicios: true };
const STYLE_LIGHT = "https://tiles.openfreemap.org/styles/positron";
const STYLE_DARK = "https://tiles.openfreemap.org/styles/dark";
// Si el mapa base no carga (sin red, bloqueo…), se usa un fondo liso del color del tema
const blankStyle = () => ({ version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": cssVar("--bg") } }] });

const state = {
  lang: localGet("lang") || "es",  // español por defecto
  weights: Object.fromEntries(CRITERIA.map((c) => [c, 2])),
  t: null, data: null, meta: null, byId: new Map(), scores: new Map(), ranking: [],
  selected: null, hovered: null, compare: [],
};

// ------------------------------------------------------------------ utilidades
function localGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
function localSet(k, v) { try { localStorage.setItem(k, v); } catch { /* sin almacenamiento */ } }
const $ = (s) => document.querySelector(s);
const fmt = (v, d = 1) => v == null || Number.isNaN(v) ? "–" :
  Number(v).toLocaleString(state.lang === "es" ? "es-ES" : "en-GB", { maximumFractionDigits: d, minimumFractionDigits: 0 });
const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const isDark = () => matchMedia("(prefers-color-scheme: dark)").matches;

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

// Misma fórmula que pipeline/normalize.py → score()
function score(props, weights) {
  let w = CRITERIA.map((c) => weights[c] || 0);
  if (w.every((x) => x === 0)) w = w.map(() => 1);
  let num = 0, den = 0;
  CRITERIA.forEach((c, i) => {
    const v = props[`${c}_norm`];
    if (v != null && !Number.isNaN(v)) { num += v * w[i]; den += w[i]; }
  });
  return den ? Math.round((num / den) * 10) / 10 : null;
}

// ------------------------------------------------------------------ carga
async function loadData() {
  try {
    const [data, meta] = await Promise.all([getJSON("data/barrios.geojson"), getJSON("data/meta.json")]);
    return { data, meta };
  } catch {
    const [data, meta] = await Promise.all([getJSON("data/barrios-demo.geojson"), getJSON("data/meta-demo.json")]);
    return { data, meta };
  }
}

async function loadLang(lang) {
  state.t = await getJSON(`i18n/${lang}.json`);
  state.lang = lang;
  document.documentElement.lang = lang;
  localSet("lang", lang);
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = state.t[el.dataset.i18n] ?? ""; });
  $("#lang-toggle").textContent = state.t.language;
  document.title = `${state.t.title} · Madrid`;
  $("#demo-banner").textContent = state.t.demoBanner;
}

// ------------------------------------------------------------------ cálculo
function recompute() {
  state.scores.clear();
  for (const f of state.data.features) state.scores.set(f.properties.barrio_id, score(f.properties, state.weights));
  state.ranking = [...state.scores.entries()].filter(([, s]) => s != null).sort((a, b) => b[1] - a[1]).map(([id]) => id);
}

// Cortes por quintiles de la puntuación actual → 5 clases de color
function breaks() {
  const vals = state.ranking.map((id) => state.scores.get(id)).sort((a, b) => a - b);
  const raw = [0.2, 0.4, 0.6, 0.8].map((q) => vals[Math.floor(q * (vals.length - 1))] ?? 50);
  // MapLibre exige cortes estrictamente crecientes
  for (let i = 1; i < raw.length; i++) if (raw[i] <= raw[i - 1]) raw[i] = raw[i - 1] + 0.01;
  return raw;
}

// ------------------------------------------------------------------ mapa
let map;
const ramp = () => ["--s1", "--s2", "--s3", "--s4", "--s5"].map(cssVar);

function initMap() {
  map = new maplibregl.Map({
    container: "map",
    style: isDark() ? STYLE_DARK : STYLE_LIGHT,
    center: [-3.7038, 40.4168], zoom: 10.6, minZoom: 9, maxZoom: 16,
    attributionControl: { compact: true },
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  let ready = false;
  const fallback = setTimeout(() => { if (!ready) map.setStyle(blankStyle()); }, 6000);
  map.on("load", () => { ready = true; clearTimeout(fallback); addLayers(); });
  map.on("style.load", () => { if (!map.getSource("barrios")) { ready = true; clearTimeout(fallback); addLayers(); } });
}

function addLayers() {
  if (map.getSource("barrios")) return;
  map.addSource("barrios", { type: "geojson", data: state.data, promoteId: "barrio_id" });
  const firstSymbol = map.getStyle().layers.find((l) => l.type === "symbol")?.id;
  map.addLayer({ id: "barrios-fill", type: "fill", source: "barrios", paint: { "fill-opacity": 0.78 } }, firstSymbol);
  map.addLayer({ id: "barrios-line", type: "line", source: "barrios",
    paint: { "line-color": cssVar("--surface"), "line-width": 1 } }, firstSymbol);
  map.addLayer({ id: "barrios-focus", type: "line", source: "barrios",
    paint: { "line-color": cssVar("--ink"),
      "line-width": ["case", ["boolean", ["feature-state", "selected"], false], 3,
        ["boolean", ["feature-state", "hover"], false], 2, 0] } });
  paint();

  map.on("mousemove", "barrios-fill", (e) => {
    const f = e.features[0];
    setHover(f.id);
    const tip = $("#tooltip");
    tip.hidden = false;
    tip.style.left = `${e.point.x}px`; tip.style.top = `${e.point.y}px`;
    tip.innerHTML = `${f.properties.nombre} · <b>${fmt(state.scores.get(f.id), 0)}</b>`;
    map.getCanvas().style.cursor = "pointer";
  });
  map.on("mouseleave", "barrios-fill", () => { setHover(null); $("#tooltip").hidden = true; map.getCanvas().style.cursor = ""; });
  map.on("click", "barrios-fill", (e) => select(e.features[0].id));
}

function paint() {
  if (!map?.getLayer("barrios-fill")) return;
  for (const [id, s] of state.scores) map.setFeatureState({ source: "barrios", id }, { score: s ?? -1 });
  const [b1, b2, b3, b4] = breaks();
  const [c1, c2, c3, c4, c5] = ramp();
  map.setPaintProperty("barrios-fill", "fill-color", ["case",
    ["<", ["coalesce", ["feature-state", "score"], -1], 0], cssVar("--line"),
    ["step", ["feature-state", "score"], c1, b1, c2, b2, c3, b3, c4, b4, c5]]);
}

function setHover(id) {
  if (state.hovered != null) map.setFeatureState({ source: "barrios", id: state.hovered }, { hover: false });
  state.hovered = id;
  if (id != null) map.setFeatureState({ source: "barrios", id }, { hover: true });
}

// ------------------------------------------------------------------ panel
function renderWeights() {
  const box = $("#weights");
  box.innerHTML = "";
  for (const c of CRITERIA) {
    const crit = state.t.criteria[c];
    const row = document.createElement("div");
    row.className = "weight";
    row.innerHTML = `<div class="weight__label"><span class="weight__name">${crit.name}</span>
      <span class="weight__hint">${crit.hint}</span></div>
      <div class="seg" role="group" aria-label="${crit.name}">
        ${state.t.levels.map((l, i) => `<button type="button" data-c="${c}" data-v="${i}" aria-pressed="${state.weights[c] === i}">${l}</button>`).join("")}
      </div>`;
    box.append(row);
  }
  box.onclick = (e) => {
    const b = e.target.closest("button[data-c]");
    if (!b) return;
    state.weights[b.dataset.c] = Number(b.dataset.v);
    box.querySelectorAll(`button[data-c="${b.dataset.c}"]`).forEach((x) => x.setAttribute("aria-pressed", x === b));
    update();
  };
}

function renderTop5() {
  const ol = $("#top5");
  const eligible = state.ranking.filter((id) => !state.byId.get(id).properties.baja_densidad);
  ol.innerHTML = eligible.slice(0, 5).map((id, i) => {
    const p = state.byId.get(id).properties;
    return `<li><button type="button" data-id="${id}"><span class="rank">${i + 1}</span>
      <span>${p.nombre}<span class="dist">${p.distrito || ""}</span></span>
      <span class="val">${fmt(state.scores.get(id), 0)}</span></button></li>`;
  }).join("");
  ol.onclick = (e) => { const b = e.target.closest("button[data-id]"); if (b) select(b.dataset.id, true); };
}

function renderLegend() {
  $(".legend__ramp").innerHTML = ramp().map((c) => `<span style="background:${c}"></span>`).join("");
}

// ------------------------------------------------------------------ ficha
function select(id, fly = false) {
  if (state.selected != null) map.setFeatureState({ source: "barrios", id: state.selected }, { selected: false });
  state.selected = id;
  if (id == null) { $("#card").hidden = true; return; }
  map.setFeatureState({ source: "barrios", id }, { selected: true });
  if (fly) {
    const f = state.byId.get(id);
    const b = new maplibregl.LngLatBounds();
    (f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates)
      .forEach((poly) => poly[0].forEach((pt) => b.extend(pt)));
    map.fitBounds(b, { padding: 120, maxZoom: 14, duration: 700 });
  }
  renderCard();
}

function deltaText(c, v) {
  const mean = state.meta.medias?.[c];
  if (v == null || mean == null || mean === 0) return "";
  const pct = ((v - mean) / Math.abs(mean)) * 100;
  if (Math.abs(pct) < 1) return `<span class="delta">≈ ${state.t.vsMean}</span>`;
  const good = (pct > 0) === HIGHER_IS_BETTER[c];
  return `<span class="delta ${good ? "good" : "bad"}">${pct > 0 ? "+" : "−"}${fmt(Math.abs(pct), 0)} % ${state.t.vsMean} · ${good ? state.t.better : state.t.worse}</span>`;
}

function renderCard() {
  const id = state.selected;
  if (id == null) return;
  const p = state.byId.get(id).properties;
  const s = state.scores.get(id);
  const pos = state.ranking.indexOf(id) + 1;
  const inCompare = state.compare.includes(id);
  const metrics = CRITERIA.map((c) => {
    const crit = state.t.criteria[c];
    const v = p[`${c}_valor`], n = p[`${c}_norm`];
    return `<div class="metric">
      <div class="metric__top"><span>${crit.name}</span>
        <span><span class="metric__val">${v == null ? state.t.noData : fmt(v)}</span> <span class="metric__unit">${v == null ? "" : crit.unit}</span></span></div>
      <div class="bar" title="${fmt(n, 0)}/100"><span style="width:${n ?? 0}%"></span><i style="left:50%"></i></div>
      ${deltaText(c, v)}
    </div>`;
  }).join("");
  const card = $("#card");
  card.hidden = false;
  card.innerHTML = `<div class="card__head"><div><h2>${p.nombre}</h2><span class="muted">${p.distrito || ""}</span></div>
      <button class="link" id="card-close" type="button">${state.t.close}</button></div>
    <div class="card__score"><strong>${fmt(s, 0)}</strong><span class="muted">${state.t.score} · ${state.t.rank.replace("{n}", pos).replace("{total}", state.ranking.length)}</span></div>
    ${p.baja_densidad ? `<p class="note">${state.t.lowDensity}</p>` : ""}
    ${metrics}
    <div class="card__actions"><button class="btn" id="card-compare" type="button">${inCompare ? state.t.compareRemove : state.t.compareAdd}</button></div>`;
  $("#card-close").onclick = () => select(null);
  $("#card-compare").onclick = () => toggleCompare(id);
}

// ------------------------------------------------------------------ comparador
function toggleCompare(id) {
  const i = state.compare.indexOf(id);
  if (i >= 0) state.compare.splice(i, 1);
  else { if (state.compare.length >= 3) state.compare.shift(); state.compare.push(id); }
  renderCompare(); renderCard();
}

function renderCompare() {
  const box = $("#compare");
  box.hidden = state.compare.length === 0;
  if (box.hidden) return;
  const rows = state.compare.map((id) => state.byId.get(id).properties);
  const best = (c) => {
    const vals = rows.map((p) => p[`${c}_norm`]).filter((v) => v != null);
    return vals.length ? Math.max(...vals) : null;
  };
  const scoreBest = Math.max(...state.compare.map((id) => state.scores.get(id) ?? -1));
  $("#compare-body").innerHTML = `<table>
    <thead><tr><th></th>${rows.map((p) => `<th>${p.nombre}</th>`).join("")}</tr></thead>
    <tbody>
      <tr><td>${state.t.score}</td>${state.compare.map((id) => `<td class="${state.scores.get(id) === scoreBest ? "best" : ""}">${fmt(state.scores.get(id), 0)}</td>`).join("")}</tr>
      ${CRITERIA.map((c) => `<tr><td>${state.t.criteria[c].name} <span class="metric__unit">(${state.t.criteria[c].unit})</span></td>
        ${rows.map((p) => `<td class="${p[`${c}_norm`] != null && p[`${c}_norm`] === best(c) && rows.length > 1 ? "best" : ""}">${fmt(p[`${c}_valor`])}</td>`).join("")}</tr>`).join("")}
    </tbody></table>`;
}

// ------------------------------------------------------------------ metodología
function renderMethod() {
  $("#method-body").innerHTML = state.t.methodBody.map((p) => `<p>${p}</p>`).join("");
  const src = state.meta.fuentes || [];
  $("#sources").innerHTML = src.length
    ? src.map((s) => `<li><a href="${s.ficha}" target="_blank" rel="noopener">${s.titulo}</a> · ${s.licencia || ""}${s.descargado ? ` · ${s.descargado.slice(0, 10)}` : ""}</li>`).join("")
    : `<li>${state.t.demoBanner}</li>`;
}

// ------------------------------------------------------------------ arranque
function update() {
  recompute(); paint(); renderTop5(); renderCompare();
  if (state.selected != null) renderCard();
}

function renderAll() {
  renderWeights(); renderLegend(); renderMethod(); update();
}

async function main() {
  const [{ data, meta }] = await Promise.all([loadData(), loadLang(state.lang)]);
  state.data = data; state.meta = meta;
  for (const f of data.features) state.byId.set(f.properties.barrio_id, f);
  $("#demo-banner").hidden = !meta.demo;
  initMap();
  renderAll();

  $("#lang-toggle").onclick = async () => { await loadLang(state.lang === "es" ? "en" : "es"); renderAll(); };
  $("#open-method").onclick = () => $("#method").showModal();
  $("#compare-clear").onclick = () => { state.compare = []; renderCompare(); renderCard(); };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && state.selected != null) select(null); });
}

main();
