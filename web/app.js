// ¿Dónde vivir? · mapa de barrios de Madrid
// Sin build: MapLibre se carga desde CDN en index.html; el resto son módulos ES.

import {
  CRITERIA, $, getJSON, esc, initialLang, loadLang, numberFormatter, dateFormatter,
} from "./common.js";

// true = "más alto es mejor" en el valor real (para decir si la diferencia con la media es buena)
const HIGHER_IS_BETTER = { alquiler: false, aire: false, transporte: true, ruido: false, verde: true, servicios: true };
const PROFILES = {
  equilibrado: { alquiler: 2, aire: 2, transporte: 2, ruido: 2, verde: 2, servicios: 2 },
  ahorro: { alquiler: 3, aire: 1, transporte: 2, ruido: 1, verde: 1, servicios: 1 },
  familia: { alquiler: 2, aire: 2, transporte: 1, ruido: 2, verde: 3, servicios: 3 },
  sincoche: { alquiler: 2, aire: 1, transporte: 3, ruido: 1, verde: 1, servicios: 2 },
  calma: { alquiler: 1, aire: 3, transporte: 1, ruido: 3, verde: 2, servicios: 1 },
};
const STYLE_LIGHT = "https://tiles.openfreemap.org/styles/positron";
const STYLE_DARK = "https://tiles.openfreemap.org/styles/dark";
const AIR_FAR_M = 2000; // a partir de aquí la ficha avisa de que el aire es poco fiable
const MAX_COMPARE = 3;
// Tipos de barrio (k-means): paleta categórica validada (orden fijo, no se recicla)
const TIPO_LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"];
const TIPO_DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23"];
const tipoColor = (j) => (isDark() ? TIPO_DARK : TIPO_LIGHT)[j % 6];
const DECIMALS = { alquiler: 1, aire: 1, transporte: 0, ruido: 0, verde: 0, servicios: 0 };

const state = {
  lang: initialLang(),
  weights: { ...PROFILES.equilibrado },
  t: null, data: null, meta: null, distritos: null,
  byId: new Map(), scores: new Map(), ranking: [], eligible: [], meanNorm: {},
  selected: null, hovered: null, compare: [],
  view: "score", // "score" = encaje; o un criterio para colorear el mapa con su valor real
  scatterX: "alquiler", // eje X del gráfico de dispersión
};
let fmt = numberFormatter(state.lang);
// Subtítulo de una zona: el distrito en la capital, «Municipio» fuera de ella
const zoneSub = (p) => (p.tipo_zona === "municipio" ? state.t.municipality
  : p.tipo_zona === "barrio" && state.t.capitalDistrict ? state.t.capitalDistrict.replace("{d}", p.distrito) : p.distrito || "");
let fmtDate = dateFormatter(state.lang);

const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const isDark = () => matchMedia("(prefers-color-scheme: dark)").matches;
const isMobile = () => matchMedia("(max-width: 820px)").matches;
const ramp = () => ["--s1", "--s2", "--s3", "--s4", "--s5"].map(cssVar);
const props = (id) => state.byId.get(id).properties;
const tpl = (s, vars) => s.replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? "");

// ------------------------------------------------------------------ cálculo
// Misma fórmula que pipeline/normalize.py → score()
export function score(p, weights) {
  let w = CRITERIA.map((c) => weights[c] || 0);
  if (w.every((x) => x === 0)) w = w.map(() => 1);
  let num = 0, den = 0;
  CRITERIA.forEach((c, i) => {
    const v = p[`${c}_norm`];
    if (v != null && !Number.isNaN(v)) { num += v * w[i]; den += w[i]; }
  });
  return den ? Math.round((num / den) * 10) / 10 : null;
}

function recompute() {
  state.scores.clear();
  for (const f of state.data.features) state.scores.set(f.properties.barrio_id, score(f.properties, state.weights));
  state.ranking = [...state.scores.entries()].filter(([, s]) => s != null)
    .sort((a, b) => b[1] - a[1]).map(([id]) => id);
  state.eligible = state.ranking.filter((id) => !props(id).baja_densidad);
}

// Valor que colorea el mapa: el encaje o el valor real del criterio elegido
const viewValue = (id, view = state.view) => view === "score" ? state.scores.get(id)
  : view === "tipo" ? props(id).tipo : props(id)[`${view}_valor`];
const hasTipos = () => Array.isArray(state.meta?.tipos) && state.meta.tipos.length > 0;

// Nombre de un tipo a partir de su centroide: sus dos puntos fuertes (≥ 60) y flojos (≤ 30)
// Nombre de un tipo: sus 2 criterios más fuertes y más flojos. Si dos tipos quedan con el
// mismo nombre (pasa con los dos grupos rurales), se usan hasta 3 para distinguirlos.
function tipoText(j, n) {
  const c = state.meta.tipos[j].centro, w = state.t.tipoWords;
  const list = (xs) => xs.length > 1 ? `${xs.slice(0, -1).join(", ")}${w.and}${xs[xs.length - 1]}` : xs.join("");
  const fuertes = CRITERIA.filter((k) => c[k] >= 60).sort((a, b) => c[b] - c[a]).slice(0, n).map((k) => w.strong[k]);
  const flojos = CRITERIA.filter((k) => c[k] <= 30).sort((a, b) => c[a] - c[b]).slice(0, n).map((k) => w.weak[k]);
  return [list(fuertes), list(flojos)].filter(Boolean).join(" · ") || w.average;
}
function tipoName(j) {
  const short = tipoText(j, 2);
  const dup = state.meta.tipos.some((_, i) => i !== j && tipoText(i, 2) === short);
  const txt = dup ? tipoText(j, 3) : short;
  return txt.charAt(0).toUpperCase() + txt.slice(1);
}
// En la rampa, más oscuro (o más luminoso en modo oscuro) = mejor; si "más bajo es mejor" se invierte
const viewRamp = (view = state.view) => view !== "score" && !HIGHER_IS_BETTER[view] ? ramp().reverse() : ramp();

// Cortes por quintiles del valor actual → 5 clases de color
function breaks(view = state.view) {
  const vals = [...state.byId.keys()].map((id) => viewValue(id, view)).filter((v) => v != null).sort((a, b) => a - b);
  const raw = [0.2, 0.4, 0.6, 0.8].map((q) => vals[Math.floor(q * (vals.length - 1))] ?? 50);
  for (let i = 1; i < raw.length; i++) if (raw[i] <= raw[i - 1]) raw[i] = raw[i - 1] + 0.01; // MapLibre exige cortes crecientes
  return raw;
}
// Color de una puntuación de encaje (top 5, ficha, comparador)
function classColor(s) {
  if (s == null) return cssVar("--line");
  const b = breaks("score"), r = ramp();
  return r[b.filter((x) => s >= x).length];
}
function viewColor(id) {
  const v = viewValue(id);
  if (state.view === "tipo") return v == null ? cssVar("--line") : tipoColor(v);
  if (v == null) return cssVar("--line");
  return viewRamp()[breaks().filter((x) => v >= x).length];
}

// ------------------------------------------------------------------ URL (enlace compartible)
// #w=232122&b=171&c=171,045 → pesos en el orden de CRITERIA, barrio abierto, comparador
function readHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  const w = h.get("w");
  if (w && /^[0-3]{6}$/.test(w)) CRITERIA.forEach((c, i) => { state.weights[c] = Number(w[i]); });
  const c = (h.get("c") || "").split(",").filter((id) => state.byId.has(id)).slice(0, MAX_COMPARE);
  state.compare = c;
  const v = h.get("v");
  state.view = CRITERIA.includes(v) || v === "tipo" ? v : "score";
  const b = h.get("b");
  return b && state.byId.has(b) ? b : null;
}
function writeHash() {
  const h = new URLSearchParams();
  h.set("w", CRITERIA.map((c) => state.weights[c]).join(""));
  if (state.selected) h.set("b", state.selected);
  if (state.compare.length) h.set("c", state.compare.join(","));
  if (state.view !== "score") h.set("v", state.view);
  history.replaceState(null, "", `#${h.toString().replace(/%2C/g, ",")}`);
}

// ------------------------------------------------------------------ mapa
let map;
const labelBefore = () => map.getStyle().layers.find((l) => l.type === "symbol")?.id;

const blankStyle = () => ({
  version: 8, sources: {},
  layers: [{ id: "bg", type: "background", paint: { "background-color": cssVar("--map-bg") } }],
});

function dataBounds() {
  const b = new maplibregl.LngLatBounds();
  for (const f of state.data.features) eachCoord(f.geometry, (pt) => b.extend(pt));
  return b;
}
function eachCoord(g, fn) {
  const polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
  polys.forEach((poly) => poly[0].forEach(fn));
}
// La ficha va a la derecha si el mapa es ancho; si no, como hoja inferior dentro del mapa (ver style.css)
const CARD_SIDE_MIN_W = 760;
const cardAtSide = () => !isMobile() && map.getContainer().clientWidth >= CARD_SIDE_MIN_W;
function mapPadding() {
  const pad = { top: 40, bottom: 40, left: 40, right: 40 };
  if (isMobile()) Object.assign(pad, { top: 16, bottom: 16, left: 16, right: 16 });
  if (state.selected == null) return pad;
  if (cardAtSide()) pad.right = 400;
  else {
    // Deja libre la parte del mapa que tapa la ficha (hoja inferior)
    const m = map.getContainer().getBoundingClientRect(), c = $("#card").getBoundingClientRect();
    if (c.height) pad.bottom = Math.max(16, Math.min(m.height * 0.6, m.bottom - c.top + 16));
  }
  // Nunca más relleno que mapa: MapLibre deja la cámara en un estado inválido (mapa en negro)
  const { clientWidth: w, clientHeight: h } = map.getContainer();
  if (pad.left + pad.right > w - 80) pad.left = pad.right = 16;
  if (pad.top + pad.bottom > h - 80) { pad.top = 16; pad.bottom = Math.max(16, h - 120); }
  return pad;
}

// Si la ficha tapa el barrio elegido, desplaza el mapa lo justo para que se vea
function ensureVisible(id) {
  const p = props(id), card = $("#card");
  if (!map || card.hidden || !map.loaded()) return; // al abrir con enlace, flyTo lo hace al cargar
  const pt = map.project([p.label_lon, p.label_lat]);
  const m = map.getContainer().getBoundingClientRect(), c = card.getBoundingClientRect();
  const x = m.left + pt.x, y = m.top + pt.y;
  const covered = x > c.left - 24 && x < c.right + 24 && y > c.top - 24 && y < c.bottom + 24;
  if (covered) map.easeTo({ center: [p.label_lon, p.label_lat], padding: mapPadding(), duration: 600 });
}

function initMap() {
  map = new maplibregl.Map({
    container: "map",
    style: isDark() ? STYLE_DARK : STYLE_LIGHT,
    bounds: dataBounds(), fitBoundsOptions: { padding: 24 },
    minZoom: 6, maxZoom: 16.5, dragRotate: false, pitchWithRotate: false,
    attributionControl: { compact: true, customAttribution: "Datos: Ayto. de Madrid, MIVAU, CRTM, EMT, © OpenStreetMap" },
  });
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  map.getCanvas().setAttribute("aria-label", state.t.mapLabel);

  // Si el mapa base no carga (sin red, bloqueo…) se usa un fondo liso del tema
  let ready = false;
  const useBlank = () => { if (!ready) { ready = true; map.setStyle(blankStyle()); } };
  const fallback = setTimeout(useBlank, 5000);
  map.on("error", (e) => { if (!map.isStyleLoaded() && /style|fetch|Failed/i.test(String(e?.error?.message))) useBlank(); });
  map.on("style.load", () => { ready = true; clearTimeout(fallback); addLayers(); });
  // La atribución compacta se abre sola al cargar y tapa la leyenda: empieza plegada (botón «i»)
  map.once("load", () => {
    document.querySelector(".maplibregl-ctrl-attrib")?.classList.remove("maplibregl-compact-show");
  });
}

function hatchImage() {
  const size = 8, c = document.createElement("canvas");
  c.width = c.height = size * 2;
  const g = c.getContext("2d");
  g.scale(2, 2);
  g.strokeStyle = cssVar("--hatch"); g.lineWidth = 1.2;
  g.beginPath();
  for (let i = -size; i <= size; i += 4) { g.moveTo(i, size); g.lineTo(i + size, 0); }
  g.stroke();
  return g.getImageData(0, 0, size * 2, size * 2);
}

function addLayers() {
  if (map.getSource("barrios")) return;
  map.addSource("barrios", { type: "geojson", data: state.data, promoteId: "barrio_id" });
  if (state.distritos) map.addSource("distritos", { type: "geojson", data: state.distritos });
  if (!map.hasImage("hatch")) map.addImage("hatch", hatchImage(), { pixelRatio: 2 });

  // Los barrios van sobre calles y edificios (semitransparentes) y bajo los nombres del mapa base
  const under = labelBefore(), over = labelBefore();
  map.addLayer({ id: "barrios-fill", type: "fill", source: "barrios",
    filter: ["!=", ["get", "baja_densidad"], true],
    paint: { "fill-opacity": 0.82, "fill-opacity-transition": { duration: 0 } } }, under);
  // Zonas casi sin viviendas: fondo neutro rayado (no compiten por el top 5)
  map.addLayer({ id: "barrios-low", type: "fill", source: "barrios",
    filter: ["==", ["get", "baja_densidad"], true], paint: { "fill-color": cssVar("--surface-2"), "fill-opacity": 0.9 } }, under);
  map.addLayer({ id: "barrios-hatch", type: "fill", source: "barrios",
    filter: ["==", ["get", "baja_densidad"], true], paint: { "fill-pattern": "hatch" } }, under);
  map.addLayer({ id: "barrios-line", type: "line", source: "barrios",
    paint: { "line-color": cssVar("--map-line"), "line-width": ["interpolate", ["linear"], ["zoom"], 10, 0.5, 14, 1.4] } }, over);
  if (state.distritos) map.addLayer({ id: "distritos-line", type: "line", source: "distritos",
    paint: { "line-color": cssVar("--map-district"), "line-width": ["interpolate", ["linear"], ["zoom"], 10, 1.1, 14, 2.4] } }, over);
  map.addLayer({ id: "barrios-focus", type: "line", source: "barrios",
    paint: { "line-color": cssVar("--ink"),
      "line-width": ["case", ["boolean", ["feature-state", "selected"], false], 3,
        ["boolean", ["feature-state", "hover"], false], 1.8, 0] } });
  paint();
  if (state.selected) map.setFeatureState({ source: "barrios", id: state.selected }, { selected: true });

  const tip = $("#tooltip");
  const HIT = ["barrios-fill", "barrios-low"];
  map.on("mousemove", HIT, (e) => {
    const f = e.features[0];
    setHover(f.id);
    const p = props(f.id), v = viewValue(f.id), crit = state.t.criteria[state.view], isTipo = state.view === "tipo";
    tip.hidden = false;
    tip.style.transform = `translate(${e.point.x + 14}px, ${e.point.y + 14}px)`;
    tip.innerHTML = `<span class="tooltip__dot" style="background:${viewColor(f.id)}"></span>
      <span><b>${esc(p.nombre)}</b><small>${esc(zoneSub(p))}</small></span>
      ${isTipo ? `<span class="tooltip__tipo">${v == null ? "" : esc(tipoName(v))}</span>` : `<span class="tooltip__score">${crit
        ? `${v == null ? "–" : fmt(v, DECIMALS[state.view])}<small>${esc(crit.unit)}</small>`
        : fmt(v, 0)}</span>`}`;
    map.getCanvas().style.cursor = "pointer";
  });
  map.on("mouseleave", HIT, () => { setHover(null); tip.hidden = true; map.getCanvas().style.cursor = ""; });
  map.on("click", HIT, (e) => select(e.features[0].id));
  map.on("click", (e) => {
    if (!map.queryRenderedFeatures(e.point, { layers: HIT }).length) select(null);
  });
}

function paint() {
  renderLegend();
  if (!map?.getLayer("barrios-fill")) return;
  for (const id of state.byId.keys()) {
    const v = viewValue(id);
    map.setFeatureState({ source: "barrios", id }, { v: v ?? 0, nodata: v == null });
  }
  if (state.view === "tipo") {
    map.setPaintProperty("barrios-fill", "fill-color", ["match", ["coalesce", ["get", "tipo"], -1],
      ...state.meta.tipos.flatMap((t) => [t.id, tipoColor(t.id)]), cssVar("--line")]);
    renderMarkers();
    return;
  }
  const [b1, b2, b3, b4] = breaks();
  const [c1, c2, c3, c4, c5] = viewRamp();
  map.setPaintProperty("barrios-fill", "fill-color", ["case",
    ["boolean", ["feature-state", "nodata"], true], cssVar("--line"),
    ["step", ["feature-state", "v"], c1, b1, c2, b2, c3, b3, c4, b4, c5]]);
  renderMarkers();
}

function setHover(id) {
  if (state.hovered === id) return;
  if (state.hovered != null) map.setFeatureState({ source: "barrios", id: state.hovered }, { hover: false });
  state.hovered = id;
  if (id != null) map.setFeatureState({ source: "barrios", id }, { hover: true });
  markScatter();
}

// Marcadores numerados del top 5 sobre el mapa
let markers = [];
function renderMarkers() {
  markers.forEach((m) => m.remove());
  // Los números del top 5 solo tienen sentido coloreando por encaje
  if (state.view !== "score") { markers = []; return; }
  markers = state.eligible.slice(0, 5).map((id, i) => {
    const p = props(id);
    const el = document.createElement("button");
    el.type = "button";
    el.className = "pin";
    el.textContent = i + 1;
    el.setAttribute("aria-label", `${i + 1}. ${p.nombre}`);
    el.onclick = (e) => { e.stopPropagation(); select(id, true); };
    return new maplibregl.Marker({ element: el }).setLngLat([p.label_lon, p.label_lat]).addTo(map);
  });
}

function flyTo(id) {
  const b = new maplibregl.LngLatBounds();
  eachCoord(state.byId.get(id).geometry, (pt) => b.extend(pt));
  map.fitBounds(b, { padding: mapPadding(), maxZoom: 12.6, duration: 800 });
}

// ------------------------------------------------------------------ panel
function renderProfiles() {
  const box = $("#profiles");
  box.innerHTML = Object.keys(PROFILES).map((k) =>
    `<button type="button" class="chip" data-p="${k}">${esc(state.t.profiles[k])}</button>`).join("");
  box.onclick = (e) => {
    const b = e.target.closest("button[data-p]");
    if (!b) return;
    state.weights = { ...PROFILES[b.dataset.p] };
    renderWeights(); update();
  };
  markProfile();
}
function markProfile() {
  const cur = CRITERIA.map((c) => state.weights[c]).join("");
  document.querySelectorAll("#profiles .chip").forEach((b) => {
    const on = CRITERIA.map((c) => PROFILES[b.dataset.p][c]).join("") === cur;
    b.setAttribute("aria-pressed", on);
  });
}

function renderWeights() {
  const box = $("#weights");
  box.innerHTML = CRITERIA.map((c) => {
    const crit = state.t.criteria[c];
    return `<div class="weight">
      <div class="weight__label" title="${esc(crit.hint)}"><span class="weight__name">${esc(crit.name)}</span></div>
      <div class="seg" role="radiogroup" aria-label="${esc(crit.name)}">
        ${state.t.levels.map((l, i) => `<button type="button" role="radio" data-c="${c}" data-v="${i}"
          aria-checked="${state.weights[c] === i}" tabindex="${state.weights[c] === i ? 0 : -1}"
          title="${esc(state.t.levelsLong[i])}">${esc(l)}</button>`).join("")}
      </div></div>`;
  }).join("");
  const set = (b) => {
    state.weights[b.dataset.c] = Number(b.dataset.v);
    box.querySelectorAll(`button[data-c="${b.dataset.c}"]`).forEach((x) => {
      x.setAttribute("aria-checked", x === b); x.tabIndex = x === b ? 0 : -1;
    });
    update();
  };
  box.onclick = (e) => { const b = e.target.closest("button[data-c]"); if (b) set(b); };
  box.onkeydown = (e) => {
    const b = e.target.closest("button[data-c]");
    if (!b || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    const v = Math.min(3, Math.max(0, Number(b.dataset.v) + (e.key === "ArrowRight" ? 1 : -1)));
    const nb = box.querySelector(`button[data-c="${b.dataset.c}"][data-v="${v}"]`);
    nb.focus(); set(nb);
  };
}

function renderTop5() {
  const ol = $("#top5");
  ol.innerHTML = state.eligible.slice(0, 5).map((id, i) => {
    const p = props(id), s = state.scores.get(id);
    return `<li><button type="button" data-id="${id}" aria-current="${id === state.selected}">
      <span class="rank">${i + 1}</span>
      <span class="top5__name">${esc(p.nombre)}<span class="dist">${esc(zoneSub(p))}</span></span>
      <span class="top5__score"><span class="val">${fmt(s, 0)}</span>
        <span class="meter"><span style="width:${s}%;background:${classColor(s)}"></span></span></span>
    </button></li>`;
  }).join("");
  ol.onclick = (e) => { const b = e.target.closest("button[data-id]"); if (b) select(b.dataset.id, true); };
}

function renderLegend() {
  const t = state.t, view = state.view, crit = t.criteria[view];
  $(".legend").classList.toggle("legend--tipos", view === "tipo");
  if (view === "tipo") {
    $(".legend__title").textContent = t.tiposTitle;
    $(".legend__ramp").innerHTML = "";
    $(".legend__ends").innerHTML = `<ul class="legend__tipos">${state.meta.tipos.map((tp) =>
      `<li><span class="sw" style="background:${tipoColor(tp.id)}"></span><span>${esc(tipoName(tp.id))}
        <small>${esc(tpl(t.tiposCount, { n: tp.n }))}</small></span></li>`).join("")}</ul>
      <p class="legend__note">${esc(t.tiposNote)}</p>`;
    return;
  }
  $(".legend__title").textContent = crit ? `${crit.name} · ${crit.unit}` : t.legend;
  $(".legend__ramp").innerHTML = viewRamp().map((c) => `<span style="background:${c}"></span>`).join("");
  const ends = $(".legend__ends");
  if (!crit) {
    ends.innerHTML = `<span>${esc(t.legendLow)}</span><span>${esc(t.legendHigh)}</span>`;
    return;
  }
  // Cortes reales bajo la rampa: el lector ve qué valores hay detrás de cada color
  const b = breaks(), d = DECIMALS[view];
  ends.innerHTML = `<span class="legend__ticks">${b.map((x) => `<span>${fmt(x, d)}</span>`).join("")}</span>
    <span class="legend__dir"><span>${esc(HIGHER_IS_BETTER[view] ? t.legendWorse : t.legendBetter)}</span><span>${esc(HIGHER_IS_BETTER[view] ? t.legendBetter : t.legendWorse)}</span></span>`;
}

function renderViews() {
  const box = $("#views"), t = state.t;
  box.setAttribute("aria-label", t.viewLabel);
  const views = ["score", ...CRITERIA, ...(hasTipos() ? ["tipo"] : [])];
  const label = (v) => v === "score" ? t.viewScore : v === "tipo" ? t.viewTipos : t.criteria[v].name;
  box.innerHTML = views.map((v) => `<button type="button" role="radio" data-v="${v}"
    class="${v === "tipo" ? "views__tipo" : ""}" aria-checked="${state.view === v}">${esc(label(v))}</button>`).join("");
  box.onclick = (e) => {
    const b = e.target.closest("button[data-v]");
    if (!b || b.dataset.v === state.view) return;
    state.view = b.dataset.v;
    box.querySelectorAll("button").forEach((x) => x.setAttribute("aria-checked", x === b));
    paint(); writeHash();
  };
  const on = box.querySelector('[aria-checked="true"]');
  if (on) box.scrollLeft = on.offsetLeft - 8; // en móvil el selector se desplaza: que se vea el activo
}

// ------------------------------------------------------------------ dispersión (enlazada al mapa)
// Encaje (Y) frente al valor real de un criterio (X). Pasar el ratón resalta el barrio en el mapa
// y viceversa; clic abre la ficha. Las zonas casi sin viviendas no se dibujan.
function niceTicks(lo, hi, n = 4) {
  const step0 = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((x) => x >= step0);
  const ticks = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) ticks.push(+v.toFixed(6));
  return ticks;
}
function renderScatter() {
  const box = $("#scatter"), t = state.t, xc = state.scatterX;
  if (!box) return;
  const sel = $("#scatter-x");
  sel.setAttribute("aria-label", t.scatterX);
  sel.innerHTML = CRITERIA.map((c) => `<option value="${c}" ${c === xc ? "selected" : ""}>${esc(t.criteria[c].name)}</option>`).join("");
  sel.onchange = () => { state.scatterX = sel.value; renderScatter(); };
  $("#scatter-title").textContent = t.scatterTitle;

  const ids = state.eligible.filter((id) => props(id)[`${xc}_valor`] != null);
  const W = box.clientWidth || 360, H = 230, m = { l: 34, r: 14, t: 16, b: 34 };
  const xs = ids.map((id) => props(id)[`${xc}_valor`]);
  // Recorte a p2-p98 para que un atípico no aplaste la nube (los de fuera se pegan al borde)
  const sorted = [...xs].sort((a, b) => a - b);
  const lo = sorted[Math.floor(0.02 * (sorted.length - 1))], hi = sorted[Math.ceil(0.98 * (sorted.length - 1))];
  const ticks = niceTicks(lo, hi);
  const x0 = Math.min(lo, ticks[0]), x1 = Math.max(hi, ticks.at(-1));
  const X = (v) => m.l + (Math.min(Math.max(v, x0), x1) - x0) / (x1 - x0 || 1) * (W - m.l - m.r);
  // Eje Y ajustado al rango real de notas (con tus pesos casi nunca van de 0 a 100)
  const sv = ids.map((id) => state.scores.get(id));
  const yt = niceTicks(Math.max(0, Math.min(...sv) - 3), Math.min(100, Math.max(...sv) + 3), 4);
  const y0 = Math.min(yt[0], Math.min(...sv)), y1 = Math.max(yt.at(-1), Math.max(...sv));
  const Y = (v) => H - m.b - (v - y0) / (y1 - y0 || 1) * (H - m.t - m.b);
  const top5 = new Set(state.eligible.slice(0, 5));
  const grid = yt.map((v) => `<line class="sc-grid" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/>
    <text class="sc-tick" x="${m.l - 6}" y="${Y(v) + 3.5}" text-anchor="end">${v}</text>`).join("");
  const xt = ticks.filter((v) => v >= x0 && v <= x1).map((v) => `<text class="sc-tick" x="${X(v)}" y="${H - m.b + 15}" text-anchor="middle">${fmt(v, 1)}</text>`).join("");
  // Los puntos del top 5 se dibujan al final para que queden encima
  const order = [...ids].sort((a, b) => top5.has(a) - top5.has(b));
  const dots = order.map((id) => {
    const p = props(id), s = state.scores.get(id);
    return `<circle class="sc-dot ${top5.has(id) ? "is-top" : ""}" data-id="${id}" cx="${X(p[`${xc}_valor`]).toFixed(1)}" cy="${Y(s).toFixed(1)}"
      r="${top5.has(id) ? 5.5 : 4}" fill="${classColor(s)}"><title>${esc(p.nombre)} · ${fmt(p[`${xc}_valor`], DECIMALS[xc])} ${esc(t.criteria[xc].unit)} · ${esc(t.score)} ${fmt(s, 0)}</title></circle>`;
  }).join("");
  const labels = state.eligible.slice(0, 5).map((id, i) => {
    const p = props(id);
    return `<text class="sc-label" x="${X(p[`${xc}_valor`]) + 8}" y="${Y(state.scores.get(id)) + 4}">${i + 1}</text>`;
  }).join("");
  box.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(`${t.scatterTitle} ${t.criteria[xc].name}`)}">
    ${grid}${xt}
    <text class="sc-axis" x="${W - m.r}" y="${H - 4}" text-anchor="end">${esc(t.criteria[xc].unit)} · ${esc(HIGHER_IS_BETTER[xc] ? t.scatterHigher : t.scatterLower)}</text>
    <g class="sc-dots">${dots}</g>${labels}</svg>`;
  const svg = box.firstElementChild;
  svg.onmouseover = (e) => { const c = e.target.closest(".sc-dot"); if (c) setHover(c.dataset.id); };
  svg.onmouseleave = () => setHover(null);
  svg.onclick = (e) => { const c = e.target.closest(".sc-dot"); if (c) select(c.dataset.id, true); };
  markScatter();
}
function markScatter() {
  document.querySelectorAll("#scatter .sc-dot").forEach((c) => {
    c.classList.toggle("is-hover", c.dataset.id === state.hovered);
    c.classList.toggle("is-sel", c.dataset.id === state.selected);
  });
  const svg = $("#scatter svg g.sc-dots");
  // El resaltado se mueve al frente para que no lo tapen otros puntos
  [state.selected, state.hovered].forEach((id) => {
    const c = id && svg?.querySelector(`[data-id="${id}"]`);
    if (c) svg.appendChild(c);
  });
}

// ------------------------------------------------------------------ buscador
// Busca primero entre las zonas (barrio, distrito o municipio) y, a partir de 3 letras, también
// direcciones y códigos postales con Photon (geocodificador abierto sobre OpenStreetMap). Al elegir una
// dirección se pone un pin y se abre la ficha de la zona que la contiene.
const PHOTON = "https://photon.komoot.io/api/";
const CM_BBOX = [-4.58, 39.88, -3.05, 41.17]; // Comunidad de Madrid
function norm(s) { return String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }

// ¿En qué zona cae un punto? (par/impar sobre los anillos de cada polígono)
function inRing(pt, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i], [xj, yj] = ring[j];
    if ((yi > pt[1]) !== (yj > pt[1]) && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}
export function zoneAt(pt, features = state.data.features) {
  for (const f of features) {
    const g = f.geometry, polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
    if (polys.some((poly) => inRing(pt, poly[0]) && !poly.slice(1).some((h) => inRing(pt, h)))) return f.properties.barrio_id;
  }
  return null;
}

// Texto corto de un resultado de Photon: «Calle Mayor 5» + «28013 Madrid»
function placeLabel(pr) {
  const street = pr.street ? `${pr.street}${pr.housenumber ? ` ${pr.housenumber}` : ""}` : "";
  const main = pr.name && pr.name !== pr.street ? pr.name : street || pr.postcode || pr.city || "";
  const sub = [main === street ? "" : street, [pr.postcode, pr.city || pr.county].filter(Boolean).join(" ")]
    .filter((x) => x && x !== main).join(" · ");
  return { main, sub };
}

let pin;
function showPlace(pt, label) {
  const id = zoneAt(pt);
  pin?.remove();
  if (!id) { toast(state.t.searchOutside); return; }
  const el = document.createElement("div");
  el.className = "addr-pin"; el.title = label;
  pin = new maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat(pt).addTo(map);
  select(id, false);
  map.flyTo({ center: pt, zoom: Math.max(map.getZoom(), 13), padding: mapPadding(), duration: 800 });
}
function initSearch() {
  const input = $("#search"), list = $("#search-list");
  let items = [], places = [], active = -1, seq = 0, timer, loading = false;
  const total = () => items.length + places.length;
  const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; };
  const draw = () => {
    const zones = items.map((id, i) => {
      const p = props(id);
      return `<li role="option" id="opt-${i}" data-i="${i}" aria-selected="${i === active}">
        <span>${esc(p.nombre)}<small>${esc(zoneSub(p))}</small></span><b>${fmt(state.scores.get(id), 0)}</b></li>`;
    }).join("");
    const addr = places.map((pl, k) => {
      const i = items.length + k;
      return `<li role="option" id="opt-${i}" data-i="${i}" aria-selected="${i === active}" class="search__place">
        <span>${esc(pl.main)}<small>${esc(pl.sub)}</small></span></li>`;
    }).join("");
    const empty = !total() && !loading ? `<li class="search__empty">${esc(state.t.searchEmpty)}</li>` : "";
    list.innerHTML = zones + (places.length ? `<li class="search__group" aria-hidden="true">${esc(state.t.searchPlaces)}</li>` + addr : "")
      + (loading && !total() ? `<li class="search__empty">${esc(state.t.searchLoading)}</li>` : "") + empty
      + (places.length ? `<li class="search__credit" aria-hidden="true">Photon · © OpenStreetMap</li>` : "");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    input.setAttribute("aria-activedescendant", active >= 0 ? `opt-${active}` : "");
  };
  const choose = (i) => {
    const label = input.value;
    input.value = ""; close(); input.blur();
    if (i < items.length) { pin?.remove(); select(items[i], true); }
    else { const pl = places[i - items.length]; showPlace(pl.pt, `${pl.main} ${pl.sub}`.trim() || label); }
  };
  async function geocode(q, my) {
    const url = `${PHOTON}?q=${encodeURIComponent(q)}&limit=5&bbox=${CM_BBOX.join(",")}`;
    try {
      const r = await fetch(url);
      const j = await r.json();
      if (my !== seq) return;
      const seen = new Set();
      places = (j.features || []).map((f) => ({ ...placeLabel(f.properties), pt: f.geometry.coordinates }))
        .filter((pl) => pl.main && !seen.has(pl.main + pl.sub) && seen.add(pl.main + pl.sub) && zoneAt(pl.pt));
    } catch { if (my === seq) places = []; }
    if (my !== seq) return;
    loading = false;
    if (active < 0 && total()) active = 0;
    if (document.activeElement === input) draw();
  }
  input.oninput = () => {
    const raw = input.value.trim(), q = norm(raw), my = ++seq;
    clearTimeout(timer);
    places = [];
    if (!q) { loading = false; return close(); }
    items = state.ranking.filter((id) => norm(`${props(id).nombre} ${zoneSub(props(id))}`).includes(q)).slice(0, 5);
    active = items.length ? 0 : -1;
    loading = raw.length >= 3;
    draw();
    if (loading) timer = setTimeout(() => geocode(raw, my), 350);
  };
  input.onkeydown = (e) => {
    if (list.hidden || !total()) { if (e.key === "Escape") { input.value = ""; close(); } return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + total()) % total(); draw();
    } else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(active); }
    else if (e.key === "Escape") { input.value = ""; close(); }
  };
  list.onmousedown = (e) => { const li = e.target.closest("li[data-i]"); if (li) { e.preventDefault(); choose(Number(li.dataset.i)); } };
  input.onblur = () => setTimeout(close, 100);
}

// ------------------------------------------------------------------ ficha
function select(id, fly = false) {
  if (state.selected != null && map?.getSource("barrios")) map.setFeatureState({ source: "barrios", id: state.selected }, { selected: false });
  state.selected = id;
  writeHash();
  renderTop5();
  markScatter();
  document.body.classList.toggle("has-card", id != null);
  if (id == null) { $("#card").hidden = true; pin?.remove(); return; }
  if (map?.getSource("barrios")) map.setFeatureState({ source: "barrios", id }, { selected: true });
  renderCard();
  if (fly) flyTo(id); else ensureVisible(id);
}

function delta(c, v) {
  const mean = state.meta.medias?.[c];
  if (v == null || mean == null || mean === 0) return "";
  const pct = ((v - mean) / Math.abs(mean)) * 100;
  if (Math.abs(pct) < 3) return `<span class="delta">${esc(state.t.same)}</span>`;
  const good = (pct > 0) === HIGHER_IS_BETTER[c];
  return `<span class="delta ${good ? "good" : "bad"}"><span aria-hidden="true">${good ? "▲" : "▼"}</span>
    ${pct > 0 ? "+" : "−"}${fmt(Math.abs(pct), 0)} % ${esc(state.t.vsMean)} · ${good ? state.t.better : state.t.worse}</span>`;
}

function weightDots(w) {
  return `<span class="dots" title="${esc(tpl(state.t.weightIs, { w: state.t.levels[w] }))}">${
    [1, 2, 3].map((i) => `<i class="${i <= w ? "on" : ""}"></i>`).join("")}</span>`;
}

function renderCard() {
  const id = state.selected;
  if (id == null) return;
  const p = props(id), s = state.scores.get(id), t = state.t;
  // El puesto se cuenta entre los barrios que pueden entrar en el top 5
  const pos = state.eligible.indexOf(id) + 1;
  const inCompare = state.compare.includes(id);
  // Por qué esta nota: la nota es Σ w·n / Σ w, así que cada criterio aporta w·n / Σ w puntos
  // (y deja de sumar w·(100 − n) / Σ w). Misma regla que score(): sin pesos, todos cuentan igual.
  let ws = Object.fromEntries(CRITERIA.map((c) => [c, p[`${c}_norm`] == null ? 0 : state.weights[c] || 0]));
  if (Object.values(ws).every((w) => w === 0)) ws = Object.fromEntries(CRITERIA.map((c) => [c, p[`${c}_norm`] == null ? 0 : 1]));
  const W = Object.values(ws).reduce((a, b) => a + b, 0) || 1;
  const aporta = (c) => ws[c] * (p[`${c}_norm`] ?? 0) / W;
  const resta = (c) => ws[c] * (100 - (p[`${c}_norm`] ?? 0)) / W;
  const activos = CRITERIA.filter((c) => ws[c] > 0);
  const names = (cs) => cs.map((c) => `<b>${esc(t.criteria[c].name)}</b>`).join(t.tipoWords.and);
  const suma = [...activos].sort((a, b) => aporta(b) - aporta(a)).filter((c) => p[`${c}_norm`] >= 50).slice(0, 2);
  const lastra = [...activos].sort((a, b) => resta(b) - resta(a)).filter((c) => p[`${c}_norm`] < 50).slice(0, 2);
  const why = [suma.length ? tpl(t.whyAdds, { a: names(suma) }) : "", lastra.length ? tpl(t.whyDrags, { a: names(lastra) }) : ""]
    .filter(Boolean).join(" ");
  const metrics = CRITERIA.map((c) => {
    const crit = t.criteria[c], v = p[`${c}_valor`], n = p[`${c}_norm`], w = state.weights[c];
    return `<li class="metric ${w === 0 ? "is-off" : ""}">
      <div class="metric__top"><span class="metric__name">${esc(crit.name)} ${weightDots(w)}</span>
        <span class="metric__val">${v == null ? esc(t.noData) : fmt(v, DECIMALS[c])} <span class="metric__unit">${v == null ? "" : esc(crit.unit)}</span></span></div>
      <div class="bar" role="img" aria-label="${fmt(n, 0)}/100"><span style="width:${n ?? 0}%"></span><i style="left:${state.meanNorm[c]}%"></i></div>
      <div class="metric__foot">${delta(c, v)}<span class="contrib">${ws[c] > 0
        ? esc(tpl(t.contrib, { p: fmt(aporta(c), 1) })) : esc(t.contribOff)}</span></div>
    </li>`;
  }).join("");
  const airFar = p.aire_dist_estacion_m > AIR_FAR_M;
  const card = $("#card");
  card.hidden = false;
  card.innerHTML = `
    <div class="card__grip" aria-hidden="true"></div>
    <header class="card__head">
      <div><span class="eyebrow">${esc(zoneSub(p))}</span><h2>${esc(p.nombre)}</h2></div>
      <button class="icon-btn" id="card-close" type="button" aria-label="${esc(t.close)}">
        <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M5 5l10 10M15 5 5 15" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>
    </header>
    <div class="card__score">
      <div class="scorebox" style="--c:${classColor(s)}"><strong>${fmt(s, 0)}</strong><span>${esc(t.outOf)}</span></div>
      <div class="card__facts">
        <span class="card__label">${esc(t.score)}</span>
        ${pos ? `<span title="${esc(t.rankHint)}">${esc(tpl(t.rank, { n: pos, total: state.eligible.length }))}</span>` : ""}
        <span class="muted">${fmt(p.poblacion, 0)} ${esc(t.population.toLowerCase())} · ${fmt(p.densidad_hab_km2, 0)} ${esc(t.density)}</span>
      </div>
    </div>
    ${why ? `<p class="why">${why}</p>` : ""}
    ${p.baja_densidad ? `<p class="note">${esc(t.lowDensity)}</p>` : ""}
    <h3 class="eyebrow">${esc(t.whyTitle)}</h3>
    <ul class="metrics">${metrics}</ul>
    <p class="fine">${esc(t.whyHint)}${airFar ? ` ${esc(tpl(t.airNote, { d: fmt(p.aire_dist_estacion_m, 0) }))}` : ""}</p>
    ${p.tipo != null && hasTipos() ? `<section class="card__tipo">
      <h3 class="eyebrow">${esc(t.tipoTitle)}</h3>
      <button type="button" class="tipo-chip" id="card-tipo"><span class="sw" style="background:${tipoColor(p.tipo)}"></span>${esc(tipoName(p.tipo))}</button>
      ${p.parecidos ? `<p class="similar"><span class="muted">${esc(t.similar)}</span> ${p.parecidos.split(",").filter((x) => state.byId.has(x))
        .map((x) => `<button type="button" class="link" data-open="${x}">${esc(props(x).nombre)}</button>`).join(", ")}</p>` : ""}
    </section>` : ""}
    <div class="card__actions">
      <button class="btn ${inCompare ? "" : "btn--primary"}" id="card-compare" type="button">${esc(inCompare ? t.compareRemove : t.compareAdd)}</button>
      <button class="btn" id="card-share" type="button">${esc(t.share)}</button>
    </div>`;
  $("#card-close").onclick = () => select(null);
  $("#card-compare").onclick = () => toggleCompare(id);
  $("#card-share").onclick = share;
  card.querySelectorAll("[data-open]").forEach((b) => { b.onclick = () => select(b.dataset.open, true); });
  const tb = $("#card-tipo");
  if (tb) tb.onclick = () => { state.view = "tipo"; renderViews(); paint(); writeHash(); };
}

async function share() {
  try { await navigator.clipboard.writeText(location.href); toast(state.t.copied); }
  catch { toast(location.href); }
}
let toastTimer;
function toast(msg) {
  const el = $("#toast");
  el.textContent = msg; el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 2200);
}

// ------------------------------------------------------------------ comparador
function toggleCompare(id) {
  const i = state.compare.indexOf(id);
  if (i >= 0) state.compare.splice(i, 1);
  else { if (state.compare.length >= MAX_COMPARE) state.compare.shift(); state.compare.push(id); }
  writeHash(); renderCompare(); renderCard();
}

function renderCompare() {
  const box = $("#compare");
  box.hidden = state.compare.length === 0;
  document.body.classList.toggle("has-compare", !box.hidden);
  if (box.hidden) return;
  const t = state.t, ids = state.compare, multi = ids.length > 1;
  const bestOf = (vals) => multi ? Math.max(...vals.filter((v) => v != null)) : null;
  const sBest = bestOf(ids.map((id) => state.scores.get(id)));
  const cell = (v, isBest, inner) => `<td class="${isBest ? "best" : ""}">${inner}${isBest ? `<span class="sr">${esc(t.compareBest)}</span>` : ""}</td>`;
  $("#compare-body").innerHTML = `<table>
    <thead><tr><th scope="col"><span class="sr">${esc(t.criteria.alquiler.name)}</span></th>${ids.map((id) => {
      const p = props(id);
      return `<th scope="col"><button type="button" class="compare__name" data-open="${id}">${esc(p.nombre)}</button>
        <small>${esc(zoneSub(p))}</small>
        <button type="button" class="icon-btn icon-btn--sm" data-remove="${id}" aria-label="${esc(t.compareRemove)}">
          <svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M5 5l10 10M15 5 5 15" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button></th>`;
    }).join("")}</tr></thead>
    <tbody>
      <tr class="compare__score"><th scope="row">${esc(t.score)}</th>${ids.map((id) => {
        const s = state.scores.get(id);
        return cell(s, s === sBest, `<span class="pill" style="--c:${classColor(s)}">${fmt(s, 0)}</span>`);
      }).join("")}</tr>
      ${CRITERIA.map((c) => {
        const best = bestOf(ids.map((id) => props(id)[`${c}_norm`]));
        return `<tr><th scope="row">${esc(t.criteria[c].name)}<small>${esc(t.criteria[c].unit)}</small></th>${ids.map((id) => {
          const p = props(id), n = p[`${c}_norm`];
          return cell(n, n != null && n === best, `<span class="cmp"><span class="cmp__val">${fmt(p[`${c}_valor`], DECIMALS[c])}</span>
            <span class="meter"><span style="width:${n ?? 0}%"></span></span></span>`);
        }).join("")}</tr>`;
      }).join("")}
    </tbody></table>`;
  $("#compare-body").onclick = (e) => {
    const r = e.target.closest("[data-remove]"), o = e.target.closest("[data-open]");
    if (r) toggleCompare(r.dataset.remove);
    else if (o) select(o.dataset.open, true);
  };
}

// ------------------------------------------------------------------ arranque
function update() {
  recompute(); paint(); renderTop5(); renderScatter(); renderCompare(); markProfile(); writeHash();
  if (state.selected != null) renderCard();
}

function renderAll() {
  fmt = numberFormatter(state.lang); fmtDate = dateFormatter(state.lang);
  $("#lang-toggle").textContent = state.t.language;
  $("#lang-toggle").setAttribute("aria-label", state.t.languageName);
  $("#lang-toggle").lang = state.lang === "es" ? "en" : "es";
  $("#search").placeholder = state.t.searchPlaceholder;
  $("#search").setAttribute("aria-label", state.t.searchPlaceholder);
  $("#method-link").href = `metodologia.html${state.lang === "en" ? "?lang=en" : ""}`;
  $("#about-link").href = `sobre.html${state.lang === "en" ? "?lang=en" : ""}`;
  $("#updated").textContent = state.meta.generado ? tpl(state.t.updated, { d: fmtDate(state.meta.generado) }) : "";
  $("#demo-banner").textContent = state.t.demoBanner;
  document.title = `${state.t.title} · ${state.t.city}`;
  map?.getCanvas().setAttribute("aria-label", state.t.mapLabel);
  renderProfiles(); renderWeights(); renderViews(); update();
}

async function loadData() {
  try {
    const [data, meta] = await Promise.all([getJSON("data/barrios.geojson"), getJSON("data/meta.json")]);
    return { data, meta };
  } catch {
    const [data, meta] = await Promise.all([getJSON("data/barrios-demo.geojson"), getJSON("data/meta-demo.json")]);
    return { data, meta };
  }
}

async function main() {
  const [{ data, meta }, t, distritos] = await Promise.all([
    loadData(), loadLang(state.lang), getJSON("data/distritos.geojson").catch(() => null)]);
  Object.assign(state, { data, meta, t, distritos: meta.demo ? null : distritos });
  for (const f of data.features) state.byId.set(f.properties.barrio_id, f);
  for (const c of CRITERIA) {
    const v = data.features.map((f) => f.properties[`${c}_norm`]).filter((x) => x != null);
    state.meanNorm[c] = v.length ? v.reduce((a, b) => a + b, 0) / v.length : 50;
  }
  $("#demo-banner").hidden = !meta.demo;
  const openId = readHash();
  initMap();
  initSearch();
  renderAll();
  if (openId) { select(openId); map.once("idle", () => flyTo(openId)); }

  $("#lang-toggle").onclick = async () => {
    state.lang = state.lang === "es" ? "en" : "es";
    state.t = await loadLang(state.lang);
    renderAll();
  };
  $("#compare-clear").onclick = () => { state.compare = []; writeHash(); renderCompare(); renderCard(); };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.selected != null && document.activeElement !== $("#search")) select(null);
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => location.reload());
}

main();
