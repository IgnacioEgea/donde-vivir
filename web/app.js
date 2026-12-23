// ¿Dónde vivir? · mapa de barrios de Madrid
// Sin build: MapLibre se carga desde CDN en index.html; el resto son módulos ES.

import {
  CREDITS, CRITERIA, $, getJSON, esc, icon, initialLang, loadLang, localGet, localSet, numberFormatter, dateFormatter,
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
// Filtro de alquiler: importe mensual de un piso de `size` m². En BUDGET_MAX no hay límite
const BUDGET_MIN = 300, BUDGET_MAX = 2500, BUDGET_STEP = 50;
const SIZES = [40, 55, 70, 90, 110], SIZE_DEFAULT = 70;
const WHERE = ["all", "capital", "muni"];
const TOP = 5, TOP_MORE = 30; // puestos que enseña el panel, plegado y desplegado
// Qué hay dentro de transporte y de ocio y servicios: se puede ver cada parte por separado
const MODES = ["cercanias", "metro", "ligero", "bus", "interurbano"];
const DAILY = ["supermercados", "farmacias", "centros_salud", "colegios", "guarderias", "mercados"];
const LEISURE = ["restaurantes", "bares_cafes", "cultura", "deporte", "centros_comerciales"];
const PARTS = { transporte: MODES, servicios: [...DAILY, ...LEISURE] };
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
  view: "score", // qué colorea el mapa: "score" (encaje), un criterio, "multi" (varios) o "tipo"
  picks: [], // criterios elegidos sobre el mapa: 0 → encaje, 1 → ese criterio, 2 o más → "multi"
  part: "", // con transporte o servicios elegidos, solo una parte (metro, colegios…)
  list: [], expanded: false, // ranking que se ve en el panel y si enseña 30
  calc: ["d:Salamanca", "m28044"], // zonas de la calculadora de presupuesto
  transit: null, // líneas, estaciones y conexiones de cada zona (data/transporte.json)
  budget: null, size: SIZE_DEFAULT, where: "all", // filtros
  cps: null, zoneCps: new Map(), cpShown: [], // código postal → zonas, zona → códigos, zonas marcadas
  lugares: [], place: null, // urbanizaciones con nombre (data/lugares.json) y la que se ha buscado: { name, id, pt }
  brief: true, // cuadro de resumen junto a la ficha (se puede cerrar)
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
// Rampa de 5 tonos: azul para el encaje y el color propio de cada criterio para sus valores
const ramp = (view = "score") => [1, 2, 3, 4, 5].map((i) => cssVar(view === "score" || view === "multi" ? `--s${i}` : `--${view}-${i}`));
const props = (id) => state.byId.get(id).properties;
const tpl = (s, vars) => s.replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? "");

// ------------------------------------------------------------------ cálculo
// Misma fórmula que pipeline/normalize.py → score(): (Σ w·√n / Σ w)². Promediar raíces castiga los
// puntos flacos: una zona con el mejor aire y sin transporte ni servicios no llega arriba.
export function score(p, weights) {
  let w = CRITERIA.map((c) => weights[c] || 0);
  if (w.every((x) => x === 0)) w = w.map(() => 1);
  let num = 0, den = 0;
  CRITERIA.forEach((c, i) => {
    const v = p[`${c}_norm`];
    if (v != null && !Number.isNaN(v)) { num += Math.sqrt(v) * w[i]; den += w[i]; }
  });
  return den ? Math.round((num / den) ** 2 * 10) / 10 : null;
}

// Qué aporta cada criterio a la nota. Con R = Σ w·√n / Σ w, la nota es R², así que cada criterio suma
// R · w·√n / Σ w puntos (y deja de sumar en proporción a w·(10 − √n)).
function contributions(p, weights = state.weights) {
  const none = CRITERIA.every((c) => !weights[c]);
  const ws = Object.fromEntries(CRITERIA.map((c) => [c, p[`${c}_norm`] == null ? 0 : none ? 1 : weights[c] || 0]));
  const W = Object.values(ws).reduce((a, b) => a + b, 0) || 1;
  const root = (c) => Math.sqrt(p[`${c}_norm`] ?? 0);
  const R = CRITERIA.reduce((a, c) => a + ws[c] * root(c), 0) / W;
  return {
    active: CRITERIA.filter((c) => ws[c] > 0),
    adds: (c) => R * ws[c] * root(c) / W,
    misses: (c) => ws[c] * (10 - root(c)) / W,
  };
}
// La nota como barra apilada: un color por criterio, y el largo total es la nota
function stackBar(id, weights) {
  const { active, adds } = contributions(props(id), weights);
  const txt = active.map((c) => `${state.t.criteria[c].name} ${fmt(adds(c), 0)}`).join(" · ");
  return `<span class="stack" role="img" aria-label="${esc(txt)}" title="${esc(txt)}">${
    active.map((c) => `<i data-k="${c}" style="width:${adds(c).toFixed(1)}%"></i>`).join("")}</span>`;
}

// ------------------------------------------------------------------ categorías elegidas
const pickWeights = () => Object.fromEntries(CRITERIA.map((c) => [c, state.picks.includes(c) ? 1 : 0]));
// Nota combinada de las categorías elegidas (todas cuentan igual); sin dato en alguna, no hay nota
const mixScore = (p) => state.picks.some((c) => p[`${c}_norm`] == null || (c === "ruido" && p.ruido_falta)) ? null : score(p, pickWeights());
// Una zona sin metro o sin cines queda en gris: no compite, y los colores se reparten entre las que tienen
function partValue(p, part) {
  return (MODES.includes(part) ? state.transit?.zonas[p.barrio_id]?.salidas?.[part] : p[`serv_${part}`]) || null;
}
const isPart = (view = state.view) => !!state.part && PARTS[view]?.includes(state.part);
const viewUnit = () => !isPart() ? state.t.criteria[state.view]?.unit
  : state.view === "transporte" ? state.t.partUnitTransit : state.part === "centros_comerciales" ? state.t.partUnitMall : state.t.partUnit;
const viewName = () => isPart() ? state.t.parts[state.part] : state.t.criteria[state.view]?.name;
const viewDecimals = (v = 0) => isPart() ? (v < 10 ? 1 : 0) : DECIMALS[state.view];
function setPicks(picks) {
  state.picks = CRITERIA.filter((c) => picks.includes(c));
  state.view = state.picks.length > 1 ? "multi" : state.picks[0] || "score";
  if (!isPart()) state.part = "";
}
// Las zonas del panel, de mejor a peor en lo que enseña el mapa. Los empates (muchos sitios sin
// nada de ruido, por ejemplo) se resuelven con el encaje, que ya ordena state.eligible.
function rankView() {
  if (state.view === "score" || state.view === "tipo") { state.list = state.eligible; return; }
  const sign = state.view === "multi" || HIGHER_IS_BETTER[state.view] ? -1 : 1;
  state.list = state.eligible.map((id, i) => [id, viewValue(id), i]).filter(([, v]) => v != null)
    .sort((a, b) => sign * (a[1] - b[1]) || a[2] - b[2]).map(([id]) => id);
}

// ------------------------------------------------------------------ filtros
const hasFilters = () => state.budget != null || state.where !== "all";
const rentFor = (p) => p.alquiler_valor == null ? null : Math.round(p.alquiler_valor * state.size / 10) * 10;
// Por qué una zona queda fuera de los filtros (null = los cumple)
function filteredOut(p) {
  if (state.where !== "all" && (state.where === "capital") !== (p.tipo_zona !== "municipio")) return "outWhere";
  if (state.budget == null) return null;
  const rent = rentFor(p);
  return rent == null ? "outNoRent" : rent > state.budget ? "outBudget" : null;
}

function recompute() {
  state.scores.clear();
  for (const f of state.data.features) state.scores.set(f.properties.barrio_id, score(f.properties, state.weights));
  state.ranking = [...state.scores.entries()].filter(([, s]) => s != null)
    .sort((a, b) => b[1] - a[1]).map(([id]) => id);
  state.eligible = state.ranking.filter((id) => !props(id).baja_densidad && !filteredOut(props(id)));
  rankView();
}

// Valor que colorea el mapa: el encaje o el valor real del criterio elegido
const viewValue = (id, view = state.view) => view === "score" ? state.scores.get(id)
  : view === "tipo" ? props(id).tipo : view === "multi" ? mixScore(props(id))
  : isPart(view) ? partValue(props(id), state.part)
  : view === "ruido" && props(id).ruido_falta ? null // dato incompleto: ni color ni puesto en «menos ruido»
  : props(id)[`${view}_valor`];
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
const viewRamp = (view = state.view) => CRITERIA.includes(view) && !HIGHER_IS_BETTER[view] ? ramp(view).reverse() : ramp(view);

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
// #w=232122&b=171&c=171,045&p=900&m=70&z=capital → pesos en el orden de CRITERIA, barrio abierto,
// comparador, alquiler máximo, m² del piso y ámbito
function readHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  const w = h.get("w");
  if (w && /^[0-3]{6}$/.test(w)) CRITERIA.forEach((c, i) => { state.weights[c] = Number(w[i]); });
  const c = (h.get("c") || "").split(",").filter((id) => state.byId.has(id)).slice(0, MAX_COMPARE);
  state.compare = c;
  const v = h.get("v");
  state.part = h.get("s") || "";
  setPicks((v || "").split(","));
  if (v === "tipo") state.view = "tipo";
  const eur = Number(h.get("p"));
  state.budget = eur >= BUDGET_MIN && eur < BUDGET_MAX ? eur : null;
  state.size = SIZES.includes(Number(h.get("m"))) ? Number(h.get("m")) : SIZE_DEFAULT;
  state.where = WHERE.includes(h.get("z")) ? h.get("z") : "all";
  const b = h.get("b");
  // Sin `pt` no se enseña: se confirma contra la lista cuando termina de cargar
  state.place = h.get("l") ? { name: h.get("l"), id: b } : null;
  return b && state.byId.has(b) ? b : null;
}
function writeHash() {
  const h = new URLSearchParams();
  h.set("w", CRITERIA.map((c) => state.weights[c]).join(""));
  if (state.selected) h.set("b", state.selected);
  if (state.selected && state.place) h.set("l", state.place.name);
  if (state.compare.length) h.set("c", state.compare.join(","));
  if (state.view !== "score") h.set("v", state.view === "tipo" ? "tipo" : state.picks.join(","));
  if (isPart()) h.set("s", state.part);
  if (state.budget != null) h.set("p", state.budget);
  if (state.size !== SIZE_DEFAULT) h.set("m", state.size);
  if (state.where !== "all") h.set("z", state.where);
  history.replaceState(null, "", `#${h.toString().replace(/%2C/g, ",")}`);
}

// ------------------------------------------------------------------ mapa
let map;
// Las zonas van encima de calles y vías del mapa base y debajo de sus nombres
function labelBefore() {
  const ls = map.getStyle().layers;
  const last = ls.findLastIndex((l) => l["source-layer"] === "transportation" && l.type !== "symbol");
  return ls.slice(last + 1).find((l) => l.type === "symbol")?.id;
}
// Nombres de pueblos, barrios y calles: blancos con borde negro, legibles sobre cualquier color
function styleLabels() {
  for (const l of map.getStyle().layers) {
    // Los números de carretera ya van dentro de su propio cartel
    if (l.type !== "symbol" || !l.layout?.["text-field"] || /shield/.test(l.id)) continue;
    map.setPaintProperty(l.id, "text-color", "#ffffff");
    map.setPaintProperty(l.id, "text-halo-color", "#000000");
    map.setPaintProperty(l.id, "text-halo-width", l["source-layer"] === "place" ? 1.8 : 1.4);
    map.setPaintProperty(l.id, "text-halo-blur", 0);
    map.setPaintProperty(l.id, "text-opacity", 1);
  }
}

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
const BRIEF_SIDE_MIN_W = 960; // con menos mapa, el resumen va dentro de la ficha (mismo umbral en style.css)
const briefAtSide = () => !$("#brief").hidden && map.getContainer().clientWidth >= BRIEF_SIDE_MIN_W && !isMobile();
const cardAtSide = () => !isMobile() && map.getContainer().clientWidth >= CARD_SIDE_MIN_W;
function mapPadding() {
  const pad = { top: 40, bottom: 40, left: 40, right: 40 };
  if (isMobile()) Object.assign(pad, { top: 16, bottom: 16, left: 16, right: 16 });
  if (state.selected == null) {
    if (cardAtSide()) Object.assign(pad, { top: 90, right: 370 }); // deja libre el panel de resultados
    return pad;
  }
  if (cardAtSide()) pad.right = briefAtSide() ? 700 : 400;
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
  const under = (r) => r.width > 0 && x > r.left - 24 && x < r.right + 24 && y > r.top - 24 && y < r.bottom + 24;
  const covered = under(c) || under($("#brief").getBoundingClientRect());
  if (covered) map.easeTo({ center: [p.label_lon, p.label_lat], padding: mapPadding(), duration: 600 });
}

function initMap() {
  map = new maplibregl.Map({
    container: "map",
    style: isDark() ? STYLE_DARK : STYLE_LIGHT,
    bounds: dataBounds(),
    fitBoundsOptions: { padding: $("#map").clientWidth >= CARD_SIDE_MIN_W ? { top: 90, right: 360, bottom: 24, left: 24 } : { top: 60, right: 24, bottom: 24, left: 24 } },
    minZoom: 6, maxZoom: 16.5, dragRotate: false, pitchWithRotate: false,
    attributionControl: { compact: true, customAttribution: `Datos: Ayto. de Madrid, Comunidad de Madrid, INE, MITECO, MIVAU · ${CREDITS}` },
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
  // La atribución se ve al cargar y se pliega (botón «i») a los 5 segundos o al mover el mapa,
  // como pide la guía de OpenStreetMap. MapLibre ya la pliega al arrastrar; aquí, el resto
  const foldCredits = () => document.querySelector(".maplibregl-ctrl-attrib")?.classList.remove("maplibregl-compact-show");
  map.once("load", () => setTimeout(foldCredits, 5000));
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

  styleLabels();
  const under = labelBefore(), over = labelBefore();
  map.addLayer({ id: "barrios-fill", type: "fill", source: "barrios",
    filter: ["!=", ["get", "baja_densidad"], true],
    paint: { "fill-opacity": ["case", ["boolean", ["feature-state", "out"], false], 0.14, ["boolean", ["feature-state", "dim"], false], 0.3, 0.82], "fill-opacity-transition": { duration: 0 } } }, under);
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
    paint: { "line-color": ["case", ["all", ["boolean", ["feature-state", "cp"], false],
        ["!", ["boolean", ["feature-state", "selected"], false]]], cssVar("--cp"), cssVar("--ink")],
      "line-width": ["case", ["boolean", ["feature-state", "selected"], false], 3,
        ["boolean", ["feature-state", "cp"], false], 3,
        ["boolean", ["feature-state", "hover"], false], 1.8, 0] } });
  paint();
  markCp(state.cpShown);
  if (state.selected) map.setFeatureState({ source: "barrios", id: state.selected }, { selected: true });

  const tip = $("#tooltip");
  const HIT = ["barrios-fill", "barrios-low"];
  map.on("mousemove", HIT, (e) => {
    const f = e.features[0];
    setHover(f.id);
    const p = props(f.id), v = viewValue(f.id), crit = state.t.criteria[state.view], isTipo = state.view === "tipo";
    const rent = state.budget != null && p.alquiler_valor ? tpl(state.t.budgetM2, { m: fmt(state.budget / p.alquiler_valor, 0) }) : "";
    tip.hidden = false;
    tip.style.transform = `translate(${e.point.x + 14}px, ${e.point.y + 14}px)`;
    tip.innerHTML = `<span class="tooltip__dot" style="background:${viewColor(f.id)}"></span>
      <span><b>${esc(p.nombre)}</b><small>${esc(zoneSub(p))}</small></span>
      ${isTipo ? `<span class="tooltip__tipo">${v == null ? "" : esc(tipoName(v))}</span>` : `<span class="tooltip__score">${crit
        ? `${v == null ? (isPart() ? "0" : "–") : fmt(v, viewDecimals(v))}<small>${esc(viewUnit())}</small>`
        : fmt(v, 0)}</span>`}
      ${state.view === "score" && v != null ? stackBar(f.id) : state.view === "multi" && v != null ? stackBar(f.id, pickWeights()) : ""}
      ${rent ? `<span class="tooltip__out">${esc(rent)}</span>` : ""}
      ${filteredOut(p) ? `<span class="tooltip__out">${esc(state.t[filteredOut(p)])}</span>` : ""}`;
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
    map.setFeatureState({ source: "barrios", id }, { v: v ?? 0, nodata: v == null, out: !!filteredOut(props(id)) });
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
  if (state.view === "tipo") { markers = []; return; } // los tipos no tienen orden
  markers = state.list.slice(0, TOP).map((id, i) => {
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
    `<button type="button" class="chip" data-p="${k}">${icon(k, 15)}${esc(state.t.profiles[k])}</button>`).join("");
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
    return `<div class="weight" data-k="${c}">
      <div class="weight__label"><span class="k-icon">${icon(c)}</span>
        <span class="weight__name">${esc(crit.short)}<small>${esc(crit.hint)}</small></span></div>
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

// Lo que se enseña de una zona en el panel: valor grande, unidad y barra
function rowValue(id) {
  const p = props(id), v = viewValue(id);
  if (state.view === "score" || state.view === "tipo") return { val: fmt(state.scores.get(id), 0), bar: stackBar(id) };
  if (state.view === "multi") return { val: fmt(v, 0), bar: stackBar(id, pickWeights()) };
  const best = viewValue(state.list[0]) || 1;
  const w = isPart() ? v / best * 100 : p[`${state.view}_norm`];
  return { val: fmt(v, viewDecimals(v)),
    bar: `<span class="stack" aria-hidden="true"><i data-k="${state.view}" style="width:${Math.max(2, w ?? 0).toFixed(1)}%"></i></span>` };
}
function renderTop5() {
  const ol = $("#top5"), t = state.t, view = state.view, n = state.list.length;
  const shown = state.list.slice(0, state.expanded ? TOP_MORE : TOP);
  const crits = CRITERIA.includes(view) || view === "multi" ? state.picks : [];
  $("#results-title").innerHTML = crits.length
    ? `<span class="results__icons">${crits.map((c) => `<span class="k-icon k-icon--sm" data-k="${c}">${icon(c, 14)}</span>`).join("")}</span>
       <span>${esc(shown.length < TOP ? t.topAny : tpl(t.topTitle, { n: shown.length }))}<small>${esc(crits.length > 1 ? crits.map((c) => t.criteria[c].short).join(" + ") : `${viewName()} · ${viewUnit()}`)}</small></span>`
    : esc(state.expanded ? t.topMine : t.top5);
  // Transporte y servicios se pueden abrir por partes: metro, cercanías, colegios, restaurantes…
  const parts = (PARTS[view] || []).filter((x) => MODES.includes(x) ? state.transit : [...state.byId.values()].some((f) => f.properties[`serv_${x}`] > 0));
  $("#results-parts").innerHTML = parts.length ? [["", t.partsAll[view]], ...parts.map((x) => [x, t.parts[x]])].map(([v, l]) =>
    `<button type="button" class="chip" data-part="${v}" aria-pressed="${state.part === v}">${esc(l)}</button>`).join("") : "";
  $("#results-parts").hidden = !parts.length;
  $("#results-parts").dataset.k = view;
  const where = $("#results-where");
  where.innerHTML = WHERE.map((w) => `<option value="${w}" ${w === state.where ? "selected" : ""}>${esc(t.where[w])}</option>`).join("");
  where.setAttribute("aria-label", t.filterWhere);

  $("#top5-note").textContent = view === "multi" ? t.multiNote : crits.length ? t.singleNote : t.top5Note;
  $("#top5-note").hidden = !n;
  const more = $("#top5-more");
  more.hidden = n <= TOP;
  more.textContent = state.expanded ? t.showLess : tpl(t.showMore, { n: Math.min(TOP_MORE, n) });
  more.setAttribute("aria-expanded", state.expanded);
  ol.classList.toggle("is-long", state.expanded);
  if (!n) {
    ol.innerHTML = `<li class="top5__empty">${esc(t.noResults)}
      <button type="button" class="btn" data-clear>${esc(t.clearFilters)}</button></li>`;
  } else {
    ol.innerHTML = shown.map((id, i) => {
      const p = props(id), { val, bar } = rowValue(id);
      const m2 = state.budget != null && p.alquiler_valor ? `<span class="dist m2">${esc(tpl(t.budgetM2, { m: fmt(state.budget / p.alquiler_valor, 0) }))}</span>` : "";
      return `<li><button type="button" data-id="${id}" aria-current="${id === state.selected}">
        <span class="rank">${i + 1}</span>
        <span class="top5__name">${esc(p.nombre)}<span class="dist">${esc(zoneSub(p))}</span>${m2}</span>
        <span class="val">${val}</span>
        ${bar}
      </button></li>`;
    }).join("");
  }
  // Pasar por una fila resalta la zona en el mapa
  ol.onmouseover = (e) => { const b = e.target.closest("button[data-id]"); if (b && map?.getSource("barrios")) setHover(b.dataset.id); };
  ol.onmouseleave = () => { if (map?.getSource("barrios")) setHover(null); };
  ol.onclick = (e) => {
    if (e.target.closest("[data-clear]")) { clearFilters(); return; }
    const b = e.target.closest("button[data-id]"); if (b) select(b.dataset.id, true);
  };
  renderTopbar();
}

// En móvil las 5 zonas quedan fuera de la pantalla al tocar los pesos: una barra fija enseña la primera
let resultsVisible = true;
function renderTopbar() {
  const bar = $("#topbar"), first = state.list[0];
  bar.hidden = !isMobile() || resultsVisible || !first || state.selected != null || state.compare.length > 0;
  if (bar.hidden) return;
  bar.innerHTML = `<span class="topbar__txt">${esc(tpl(state.t.topbar, { z: props(first).nombre }))}</span>
    <b>${rowValue(first).val}</b><span class="topbar__go">${esc(state.t.topbarSee)}</span>`;
}

// Zonas que se pueden elegir en la calculadora: un distrito entero («d:Salamanca»), un barrio o un municipio
function calcZone(key) {
  if (state.byId.has(key)) return { name: props(key).nombre, eur: props(key).alquiler_valor };
  const name = key.slice(2);
  const ps = state.data.features.map((f) => f.properties).filter((p) => p.distrito === name && p.alquiler_valor != null);
  const pop = ps.reduce((a, p) => a + p.poblacion, 0);
  return pop ? { name, eur: ps.reduce((a, p) => a + p.alquiler_valor * p.poblacion, 0) / pop } : null;
}
function calcOptions(sel) {
  const t = state.t, all = state.data.features.map((f) => f.properties).filter((p) => p.alquiler_valor != null);
  const byName = (a, b) => a[1].localeCompare(b[1], "es");
  const group = (label, xs) => `<optgroup label="${esc(label)}">${xs.sort(byName).map(([v, n]) =>
    `<option value="${esc(v)}" ${v === sel ? "selected" : ""}>${esc(n)}</option>`).join("")}</optgroup>`;
  const muni = all.filter((p) => p.tipo_zona === "municipio"), barrios = all.filter((p) => p.tipo_zona !== "municipio");
  return group(t.calcDistricts, [...new Set(barrios.map((p) => p.distrito).filter(Boolean))].map((d) => [`d:${d}`, d]))
    + group(t.calcMuni, muni.map((p) => [p.barrio_id, p.nombre]))
    + group(t.calcBarrios, barrios.map((p) => [p.barrio_id, p.nombre]));
}
function renderFilters() {
  const t = state.t, box = $("#filters");
  box.innerHTML = `
    <div class="budget" data-k="alquiler">
      <div class="budget__head"><label for="budget-eur">${esc(t.budget)}</label>
        <span class="budget__eur"><input type="number" id="budget-eur" inputmode="numeric" min="${BUDGET_MIN}" max="${BUDGET_MAX}" step="${BUDGET_STEP}"
          placeholder="${esc(t.budgetAny)}" value="${state.budget ?? ""}"><span>${esc(t.budgetUnit)}</span></span></div>
      <input type="range" id="budget" aria-label="${esc(t.budget)}" min="${BUDGET_MIN}" max="${BUDGET_MAX}" step="${BUDGET_STEP}" value="${state.budget ?? BUDGET_MAX}">
      <div class="budget__foot"><label for="budget-size">${esc(t.budgetSize)}</label>
        <select id="budget-size" class="select">${SIZES.map((m) => `<option value="${m}" ${m === state.size ? "selected" : ""}>${m} m²</option>`).join("")}</select></div>
      <p class="budget__fit" id="filters-note" role="status"></p>
      <div class="calc" id="calc"></div>
      <p class="fine">${esc(t.budgetNote)}</p>
    </div>
    <h3 class="filters__where" id="where-title">${esc(t.filterWhere)}</h3>
    <div class="seg seg--3" role="radiogroup" aria-labelledby="where-title">${WHERE.map((w) =>
      `<button type="button" role="radio" data-w="${w}">${esc(t.where[w])}</button>`).join("")}</div>`;
  const range = $("#budget"), eur = $("#budget-eur");
  range.oninput = () => { const v = Number(range.value); state.budget = v >= BUDGET_MAX ? null : v; eur.value = state.budget ?? ""; update(); };
  eur.oninput = () => {
    const v = Math.round(Number(eur.value));
    // A medio escribir («9» de 900) todavía no es un presupuesto
    state.budget = v >= BUDGET_MIN && v < BUDGET_MAX ? v : null;
    range.value = state.budget ?? BUDGET_MAX;
    update();
  };
  $("#budget-size").onchange = (e) => { state.size = Number(e.target.value); update(); };
  $("#calc").onchange = (e) => {
    const i = e.target.dataset?.calc;
    if (i == null) return;
    state.calc[i] = e.target.value; markFilters();
    $("#calc").querySelector(`[data-calc="${i}"]`).focus();
  };
  const seg = box.querySelector(".seg");
  seg.onclick = (e) => { const b = e.target.closest("[data-w]"); if (b) setWhere(b.dataset.w); };
  seg.onkeydown = (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key], b = e.target.closest("[data-w]");
    if (!step || !b) return;
    e.preventDefault();
    const nb = seg.children[Math.min(WHERE.length - 1, Math.max(0, WHERE.indexOf(b.dataset.w) + step))];
    nb.focus(); setWhere(nb.dataset.w);
  };
}
function setWhere(w) {
  state.where = w; update();
  // El mapa encuadra el ámbito elegido
  if (state.selected == null) fitZones([...state.byId.keys()].filter((id) => filteredOut(props(id)) !== "outWhere"));
}
function markFilters() {
  const t = state.t, range = $("#budget");
  range.setAttribute("aria-valuetext", state.budget == null ? t.budgetAny : tpl(t.budgetValue, { e: fmt(state.budget, 0) }));
  range.style.setProperty("--pct", `${((state.budget ?? BUDGET_MAX) - BUDGET_MIN) / (BUDGET_MAX - BUDGET_MIN) * 100}%`);
  document.querySelectorAll("#filters [data-w]").forEach((x) => {
    x.setAttribute("aria-checked", x.dataset.w === state.where); x.tabIndex = x.dataset.w === state.where ? 0 : -1;
  });
  const total = state.ranking.filter((id) => !props(id).baja_densidad && filteredOut(props(id)) !== "outWhere").length;
  $("#filters-note").textContent = state.budget == null ? t.budgetAsk
    : tpl(t.budgetFit, { e: fmt(state.budget, 0), m: state.size, n: state.eligible.length, total });
  // Lo mismo en dos zonas: cuántos metros da el presupuesto (o cuánto cuesta el piso si aún no hay)
  const rows = state.calc.map((k) => calcZone(k));
  const size = (z) => state.budget / z.eur, price = (z) => z.eur * state.size;
  const max = Math.max(...rows.filter((z) => z?.eur).map(state.budget == null ? price : size), 1);
  $("#calc").innerHTML = rows.map((z, i) => {
    const v = z?.eur ? (state.budget == null ? price(z) : size(z)) : null, rent = z?.eur ? fmt(Math.round(price(z) / 10) * 10, 0) : "";
    return `<div class="calc__row">
      <select class="select" data-calc="${i}" aria-label="${esc(tpl(t.calcZone, { n: i + 1 }))}">${calcOptions(state.calc[i])}</select>
      <b>${v == null ? esc(t.noData) : state.budget == null ? `${rent} €` : `${fmt(v, 0)} m²`}</b>
      <span class="stack" aria-hidden="true"><i style="width:${v == null ? 0 : (v / max * 100).toFixed(1)}%"></i></span>
      <small>${v == null ? "" : esc(tpl(state.budget == null ? t.calcPrice : t.calcRent, { e: rent, m: state.size, u: fmt(z.eur, 1) }))}</small></div>`;
  }).join("");
}
function clearFilters() { state.budget = null; state.where = "all"; renderFilters(); update(); }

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
  $(".legend__title").innerHTML = crit ? `<span class="k-icon k-icon--sm" data-k="${view}">${icon(view, 13)}</span><span>${esc(viewName())}<small>${esc(viewUnit())}</small></span>`
    : esc(view === "multi" ? state.picks.map((c) => t.criteria[c].short).join(" + ") : t.legend);
  $(".legend__ramp").innerHTML = viewRamp().map((c) => `<span style="background:${c}"></span>`).join("");
  const ends = $(".legend__ends");
  if (!crit) {
    ends.innerHTML = `<span>${esc(t.legendLow)}</span><span>${esc(t.legendHigh)}</span>`;
    return;
  }
  // Cortes reales bajo la rampa: el lector ve qué valores hay detrás de cada color
  const b = breaks();
  ends.innerHTML = `<span class="legend__ticks">${b.map((x) => `<span>${fmt(x, viewDecimals(x))}</span>`).join("")}</span>
    <span class="legend__dir"><span>${esc(HIGHER_IS_BETTER[view] ? t.legendWorse : t.legendBetter)}</span><span>${esc(HIGHER_IS_BETTER[view] ? t.legendBetter : t.legendWorse)}</span></span>`;
}

function renderViews() {
  const box = $("#views"), t = state.t;
  box.setAttribute("aria-label", t.viewLabel);
  const views = ["score", ...CRITERIA, ...(hasTipos() ? ["tipo"] : [])];
  if (state.picks.length) state.scatterX = state.picks.at(-1); // el gráfico sigue al mapa
  const label = (v) => v === "score" ? t.viewScore : v === "tipo" ? t.viewTipos : t.criteria[v].short;
  box.innerHTML = views.map((v) => `<button type="button" data-v="${v}"
    class="${v === "tipo" ? "views__tipo" : ""}" data-k="${v}" aria-pressed="${state.view === v || (state.view !== "tipo" && state.picks.includes(v))}">${icon(v, 15)}${esc(label(v))}</button>`).join("");
  box.onclick = (e) => {
    const b = e.target.closest("button[data-v]");
    if (!b) return;
    const v = b.dataset.v;
    // Las categorías se suman y se quitan; «Encaje» y «Tipos de zona» van solos
    if (v === "tipo") { state.picks = []; state.part = ""; state.view = "tipo"; }
    else setPicks(v === "score" ? [] : state.picks.includes(v) ? state.picks.filter((c) => c !== v) : [...state.picks, v]);
    showView();
    box.querySelector(`[data-v="${v}"]`)?.focus({ preventScroll: true });
  };
  const on = box.querySelector('[aria-pressed="true"]');
  if (on) box.scrollLeft = on.offsetLeft - 8; // en móvil el selector se desplaza: que se vea el activo
}

// Cambia lo que enseñan el mapa y el panel de la derecha (que se abre, aunque estuviera plegado)
function showView() {
  if (state.selected != null) select(null);
  rankView();
  renderViews(); paint(); renderTop5(); renderScatter(); writeHash();
  openResults(true);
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
  if (ids.length < 3) { box.innerHTML = `<p class="fine">${esc(t.noResults)}</p>`; return; }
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
      r="${top5.has(id) ? 5.5 : 4}" fill="var(--${xc})"><title>${esc(p.nombre)} · ${fmt(p[`${xc}_valor`], DECIMALS[xc])} ${esc(t.criteria[xc].unit)} · ${esc(t.score)} ${fmt(s, 0)}</title></circle>`;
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
// - Código postal: se resuelve en el navegador con data/codigos-postales.json (qué zonas reparte cada uno).
//   Photon no sirve para esto: con un código suelto devuelve calles cualesquiera.
// - Urbanizaciones, colonias y pedanías: data/lugares.json dice en qué zona cae cada una. Abren la ficha de esa zona.
// - Texto: primero las zonas (barrio, distrito o municipio) y esos lugares y, desde 3 letras, calles y direcciones con
//   Photon (geocodificador abierto sobre OpenStreetMap). Al elegir una dirección se pone un pin y se abre
//   la ficha de la zona que la contiene.
const PHOTON = "https://photon.komoot.io/api/";
const CM_BBOX = [-4.58, 39.88, -3.05, 41.17]; // Comunidad de Madrid
function norm(s) { return String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }

// «Urbanización Parque Lagos» y «parquelagos» se buscan igual (como clave() en scripts/build_lugares.py)
const GENERIC = /^(urbanizacion|urb|colonia|conjunto residencial|residencial|barrio)\b\.?\s*(de\s+)?/;
function placeKey(s) {
  const n = norm(s).trim();
  return (n.replace(GENERIC, "") || n).replace(/[^a-z0-9]/g, "");
}
const zoneWhere = (id) => tpl(props(id).tipo_zona === "municipio" ? state.t.placeIn : state.t.placeInCapital, { z: props(id).nombre });
function findPlaces(q, limit = 5) {
  const k = placeKey(q);
  if (k.length < 2) return [];
  return state.lugares.filter((l) => l.key.includes(k))
    .sort((x, y) => (y.key === k) - (x.key === k) || y.key.startsWith(k) - x.key.startsWith(k) || x.key.length - y.key.length)
    .slice(0, limit);
}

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
function dropPin(pt, label, text = "") {
  pin?.remove();
  const el = document.createElement("div");
  el.className = "addr-pin"; el.title = label;
  if (text) el.innerHTML = `<span>${esc(text)}</span>`;
  pin = new maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat(pt).addTo(map);
}
// `lugar`: urbanización de la lista, que ya sabe su zona y da nombre al pin y a la ficha
function showPlace(pt, label, outside = state.t.searchOutside, lugar = null) {
  const id = lugar?.id ?? zoneAt(pt);
  pin?.remove(); markCp([]);
  if (!id) { toast(outside); return; }
  dropPin(pt, label, lugar?.name);
  select(id, false, lugar);
  map.flyTo({ center: pt, zoom: Math.max(map.getZoom(), 13), padding: mapPadding(), duration: 800 });
}
// Marca en el mapa las zonas de un código postal: contorno grueso y el resto atenuado
function markCp(ids) {
  if (!ids.length && !state.cpShown.length) return;
  state.cpShown = ids;
  if (!map?.getLayer("barrios-focus")) return; // al cargar las capas se vuelve a llamar
  for (const id of state.byId.keys()) {
    const cp = ids.includes(id);
    map.setFeatureState({ source: "barrios", id }, { cp, dim: ids.length > 0 && !cp });
  }
}
function showCp(ids) { markCp(ids); fitZones(ids); }
function fitZones(ids) {
  const b = new maplibregl.LngLatBounds();
  ids.forEach((id) => eachCoord(state.byId.get(id).geometry, (pt) => b.extend(pt)));
  map.fitBounds(b, { padding: mapPadding(), maxZoom: 13, duration: 800 });
}
const cpZones = (cp) => (state.cps?.[cp] || []).filter((id) => state.byId.has(id));

function initSearch() {
  const input = $("#search"), list = $("#search-list");
  // groups: [{ title, options: [{ kind: "zone"|"cp"|"place", … }] }]; las opciones se numeran seguidas
  let groups = [], options = [], active = -1, seq = 0, timer, message = "", credit = false;
  const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); active = -1; };
  const zoneOption = (id) => ({ kind: "zone", id, main: props(id).nombre, sub: zoneSub(props(id)) });
  const lugarOption = (l) => ({ kind: "lugar", lugar: l, zone: l.id, main: l.name, sub: zoneWhere(l.id) });
  const show = (gs, msg = "", withCredit = false) => {
    groups = gs.filter((g) => g.options.length);
    options = groups.flatMap((g) => g.options);
    message = msg; credit = withCredit;
    active = options.length ? Math.max(0, Math.min(active, options.length - 1)) : -1;
    draw();
  };
  const draw = () => {
    let i = 0;
    list.innerHTML = groups.map((g) => (g.title ? `<li class="search__group" role="presentation">${esc(g.title)}</li>` : "")
      + g.options.map((o) => {
        const n = i++;
        return `<li role="option" id="opt-${n}" data-i="${n}" data-id="${esc(o.id ?? o.kind)}" aria-selected="${n === active}">
          <span class="search__ico">${icon(o.kind === "cp" ? "cp" : "pin", 16)}</span>
          <span class="search__txt">${esc(o.main)}<small>${esc(o.sub)}</small></span>${o.zone ?? o.id ? `<b>${fmt(state.scores.get(o.zone ?? o.id), 0)}</b>` : ""}</li>`;
      }).join("")).join("")
      + (message ? `<li class="search__empty" role="presentation">${esc(message)}</li>` : "")
      + (credit ? `<li class="search__credit" role="presentation">Photon · © OpenStreetMap</li>` : "");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    input.setAttribute("aria-activedescendant", active >= 0 ? `opt-${active}` : "");
  };
  const reset = () => { seq++; clearTimeout(timer); input.value = ""; close(); input.blur(); };
  const choose = (o) => {
    if (o.kind === "cp") { input.value = o.cp; active = -1; search(); return; }
    reset();
    if (o.kind === "zone") {
      pin?.remove();
      // Al elegir una zona de un código postal se mantienen marcadas las demás
      if (!state.cpShown.includes(o.id)) markCp([]);
      select(o.id, true);
    } else if (o.kind === "lugar") showPlace(o.lugar.pt, `${o.main} · ${o.sub}`, undefined, o.lugar);
    else showPlace(o.pt, `${o.main} ${o.sub}`.trim());
  };

  // Código postal completo → sus zonas (y se marcan en el mapa); incompleto → los que empiezan así
  function searchCp(q) {
    const t = state.t;
    if (!"28".startsWith(q.slice(0, 2))) return show([], t.searchCpOutside);
    if (q.length < 5) {
      const cps = Object.keys(state.cps).filter((cp) => cp.startsWith(q) && cpZones(cp).length).slice(0, 7);
      return show([{ title: t.searchCpMany, options: cps.map((cp) => ({
        kind: "cp", cp, main: cp, sub: cpZones(cp).slice(0, 3).map((id) => props(id).nombre).join(", ") })) }],
      cps.length ? "" : t.searchEmpty);
    }
    const zones = cpZones(q);
    if (!zones.length) return show([], tpl(t.searchCpUnknown, { cp: q }));
    if (map?.getLayer("barrios-focus")) showCp(zones);
    show([{ title: tpl(t.searchCp, { cp: q }), options: zones.map(zoneOption) }]);
  }

  async function geocode(q, base, my) {
    const t = state.t, found = base.some((g) => g.options.length);
    const listed = new Set(base.flatMap((g) => g.options).map((o) => `${placeKey(o.main)}|${o.zone ?? o.id}`));
    try {
      const url = `${PHOTON}?q=${encodeURIComponent(q)}&limit=5&bbox=${CM_BBOX.join(",")}`;
      const ask = () => fetch(url, { signal: AbortSignal.timeout(6000) }).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });
      // Photon es un servicio público y a veces corta: un segundo intento si la búsqueda sigue vigente
      const j = await ask().catch((e) => { if (my !== seq) throw e; return ask(); });
      if (my !== seq) return;
      const seen = new Set();
      const places = (j.features || []).map((f) => ({ kind: "place", ...placeLabel(f.properties), pt: f.geometry.coordinates }))
        .filter((pl) => pl.main && !seen.has(pl.main + pl.sub) && seen.add(pl.main + pl.sub) && zoneAt(pl.pt)
          && !listed.has(`${placeKey(pl.main)}|${zoneAt(pl.pt)}`));
      show([...base, { title: t.searchPlaces, options: places }], found || places.length ? "" : t.searchEmpty, places.length > 0);
    } catch {
      if (my === seq) show(base, found ? "" : t.searchError);
    }
  }

  function search() {
    const raw = input.value.trim(), q = norm(raw), my = ++seq;
    clearTimeout(timer);
    if (!q) { markCp([]); return close(); }
    const cp = q.match(/^(?:c\.?\s?p\.?\s*)?(\d{1,5})$/)?.[1];
    if (cp && state.cps) return searchCp(cp);
    markCp([]);
    const zones = state.ranking.filter((id) => norm(`${props(id).nombre} ${zoneSub(props(id))}`).includes(q))
      // Primero los nombres que empiezan por lo escrito; a igualdad, por encaje
      .sort((a, b) => norm(props(b).nombre).startsWith(q) - norm(props(a).nombre).startsWith(q)).slice(0, 5).map(zoneOption);
    const remote = raw.length >= 3;
    const base = [{ options: zones }, { title: state.t.searchLugares, options: findPlaces(raw).map(lugarOption) }];
    show(base, base.some((g) => g.options.length) ? "" : remote ? state.t.searchLoading : state.t.searchEmpty);
    if (remote) timer = setTimeout(() => geocode(raw, base, my), 350);
  }
  input.oninput = () => { active = -1; search(); };
  input.onfocus = () => { if (input.value.trim()) search(); };
  input.onkeydown = (e) => {
    if (e.key === "Escape") { reset(); markCp([]); return; }
    if (list.hidden || !options.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + options.length) % options.length; draw();
    } else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(options[active]); }
  };
  list.onmousedown = (e) => {
    e.preventDefault(); // el buscador no pierde el foco
    const li = e.target.closest("li[data-i]");
    if (li) choose(options[Number(li.dataset.i)]);
  };
  input.onblur = () => setTimeout(() => { if (document.activeElement !== input) close(); }, 100);

  $("#locate").onclick = () => {
    const fail = () => toast(state.t.locateError);
    if (!navigator.geolocation) { fail(); return; }
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => showPlace([coords.longitude, coords.latitude], state.t.locate, state.t.locateOutside),
      fail, { timeout: 10000, maximumAge: 60000 });
  };
}

// ------------------------------------------------------------------ ficha
function select(id, fly = false, place = null) {
  if (id !== state.selected) state.brief = true;
  if (state.place?.pt && !place) pin?.remove();
  state.place = place;
  if (state.selected != null && map?.getSource("barrios")) map.setFeatureState({ source: "barrios", id: state.selected }, { selected: false });
  state.selected = id;
  writeHash();
  renderTop5();
  markScatter();
  document.body.classList.toggle("has-card", id != null);
  if (id == null) { $("#card").hidden = true; $("#brief").hidden = true; pin?.remove(); markCp([]); return; }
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

// «CP 28012, 28013» (con muchos, solo los primeros: van de más a menos importantes)
function cpText(id) {
  const cps = state.zoneCps.get(id) || [];
  return cps.length ? `${state.t.cpLabel} ${cps.slice(0, 5).join(", ")}${cps.length > 5 ? "…" : ""}` : "";
}

function weightDots(w) {
  return `<span class="dots" title="${esc(tpl(state.t.weightIs, { w: state.t.levels[w] }))}">${
    [1, 2, 3].map((i) => `<i class="${i <= w ? "on" : ""}"></i>`).join("")}</span>`;
}

// Cómo te mueves: conexiones directas, estaciones y líneas de cada modo
// Texto claro u oscuro según el color oficial de la línea
function lineChip(mode, line) {
  const col = state.transit.colores[mode]?.[line];
  if (!/^#[0-9a-f]{6}$/i.test(col || "")) return `<span class="line">${esc(line)}</span>`;
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(col.slice(i, i + 2), 16));
  return `<span class="line" style="background:${col};border-color:${/^#f{6}$/i.test(col) ? "" : col};color:${0.299 * r + 0.587 * g + 0.114 * b > 150 ? "#17181b" : "#fff"}">${esc(line)}</span>`;
}
function transitSection(id) {
  const z = state.transit?.zonas[id], t = state.t;
  if (!z) return "";
  const modes = MODES.filter((m) => z.lineas?.[m]);
  const direct = (z.directo || []).map(([hub, line, mode, min]) =>
    `<li>${lineChip(mode, line)}<span>${esc(hub)}</span><b>${esc(tpl(t.minutes, { m: min }))}</b></li>`).join("");
  return `<section class="card__more" data-k="transporte">
    <h3 class="eyebrow">${esc(t.transitTitle)}</h3>
    ${z.tren_a_pie != null ? `<p class="card__lead">${esc(tpl(t.railWalk, { p: z.tren_a_pie }))}${
      z.estaciones?.length ? ` <span class="muted">${esc([...new Set(z.estaciones.map(([n]) => n))].join(", "))}</span>` : ""}</p>` : ""}
    ${modes.length ? `<ul class="modes">${modes.map((m) => `<li><div class="modes__head"><b>${esc(t.parts[m])}</b>
      <span class="muted">${esc(tpl(t.perHour, { n: fmt(z.salidas?.[m] ?? 0, z.salidas?.[m] < 10 ? 1 : 0) }))}</span></div>
      <div class="lines">${z.lineas[m].map((l) => lineChip(m, l)).join("")}${z.mas?.[m] ? `<span class="muted">${esc(tpl(t.moreLines, { n: z.mas[m] }))}</span>` : ""}</div></li>`).join("")}</ul>`
      : `<p class="card__lead">${esc(t.noTransit)}</p>`}
    ${direct ? `<h4>${esc(t.directTitle)}</h4><ul class="direct">${direct}</ul>` : ""}
  </section>`;
}
// Qué hay a pie de casa: día a día y ocio, con la media de la Comunidad para comparar
function servicesSection(p) {
  const t = state.t;
  const block = (title, cats) => {
    const rows = cats.filter((c) => p[`serv_${c}`] != null).map((c) =>
      `<li><span>${esc(t.parts[c])}</span><b>${fmt(p[`serv_${c}`], p[`serv_${c}`] < 10 ? 1 : 0)}</b><small>${esc(tpl(t.meanIs, { v: fmt(state.servMean[c], 1) }))}</small></li>`);
    return rows.length ? `<h4>${esc(title)}</h4><ul class="places">${rows.join("")}</ul>` : "";
  };
  return `<section class="card__more" data-k="servicios"><h3 class="eyebrow">${esc(t.placesTitle)}</h3>
    ${block(t.placesDaily, DAILY)}${block(t.placesLeisure, LEISURE)}<p class="fine">${esc(t.placesNote)}</p></section>`;
}

// ------------------------------------------------------------------ resumen de la zona
// Texto hecho con reglas a partir de los datos, sin nada escrito a mano por zona:
// - Un criterio es un punto a favor si puntúa 60 o más y además mejora la media; en contra, si puntúa 40 o
//   menos y además la empeora. Lo demás se queda en «normal».
// - «Ideal si…» compara el puesto de la zona con los pesos de cada perfil.
const GOOD_FROM = 60, BAD_TO = 40, MIN_GAP = 0.05;
const IDEAL_TOP = 0.2, UNFIT_FROM = 0.6;
// El criterio que define cada perfil manda: nunca «ideal si quieres gastar poco» con el alquiler en «Lo malo»
const PROFILE_KEY = { ahorro: "alquiler", sincoche: "transporte", calma: "ruido" };
let profileRanks;
function rankIn(weights) {
  const ids = [...state.byId.keys()].filter((id) => !props(id).baja_densidad);
  const s = new Map(ids.map((id) => [id, score(props(id), weights)]));
  return new Map(ids.sort((a, b) => s.get(b) - s.get(a)).map((id, i) => [id, i / ids.length]));
}
function verdictFor(id) {
  const ids = state.ranking.filter((x) => !props(x).baja_densidad), at = ids.indexOf(id) / ids.length;
  if (props(id).baja_densidad) return "empty";
  return at < 0.1 ? "top" : at < 0.35 ? "good" : at < 0.7 ? "mid" : "low";
}
function briefLine(c, good, p) {
  const t = state.t.brief, z = state.transit?.zonas[p.barrio_id], v = p[`${c}_valor`];
  // Fuera de la capital el dato solo cuenta carreteras, trenes y aviones: no se puede decir que no haya ruido.
  // Y con menos del 0,5 % se redondea a «menos del 1 %», porque «solo el 0 %» suena raro
  const low = v < 0.5;
  const text = c === "ruido" && good && p.tipo_zona === "municipio" ? (low ? t.silentTown : t.quietTown)
    : c === "ruido" && good && low ? t.silent : t[good ? "pros" : "cons"][c];
  let s = tpl(text, {
    v: fmt(v, DECIMALS[c]), mean: fmt(state.meta.medias?.[c], DECIMALS[c]), e: fmt(rentFor(p), 0), m: state.size });
  if (c === "transporte" && z) {
    const pct = z.tren_a_pie || 0;
    if (good ? pct >= 50 : pct < 50) s += ` ${pct ? tpl(t.rail, { p: fmt(pct, 0) }) : t.noRail}`;
  }
  return s;
}
// Municipios con el ruido a medias: al mapa oficial le falta una autovía
const noiseGap = (p) => tpl(state.t.noiseGap, { v: p.ruido_falta });
function briefHtml(id) {
  const p = props(id), t = state.t.brief, mean = state.meta.medias || {};
  // Una diferencia de menos del 5 % con la media no es un punto a favor ni en contra
  const gap = (c) => (HIGHER_IS_BETTER[c] ? 1 : -1) * (p[`${c}_valor`] - mean[c]) / Math.abs(mean[c] || 1);
  const n = (c) => p[`${c}_norm`];
  const noKey = (k) => PROFILE_KEY[k] && PROFILE_KEY[k] === "ruido" && !!p.ruido_falta; // con el ruido a medias no se recomienda (ni desaconseja) por tranquilidad
  const has = CRITERIA.filter((c) => n(c) != null && !(c === "ruido" && p.ruido_falta));
  const good = has.filter((c) => n(c) >= GOOD_FROM && gap(c) >= MIN_GAP).sort((a, b) => n(b) - n(a));
  const bad = has.filter((c) => n(c) <= BAD_TO && gap(c) <= -MIN_GAP).sort((a, b) => n(a) - n(b));
  const mid = has.filter((c) => !good.includes(c) && !bad.includes(c)).map((c) => state.t.criteria[c].name.toLowerCase());
  const and = state.t.tipoWords.and;
  const join = (xs, last = and) => xs.length > 1 ? `${xs.slice(0, -1).join(", ")}${last}${xs.at(-1)}` : xs.join("");
  let ideal = "";
  if (!p.baja_densidad) {
    profileRanks ??= Object.keys(PROFILES).filter((k) => k !== "equilibrado").map((k) => [k, rankIn(PROFILES[k])]);
    const at = profileRanks.map(([k, r]) => [k, r.get(id)]).sort((a, b) => a[1] - b[1]);
    const yes = at.filter(([k, x]) => x < IDEAL_TOP && !noKey(k) && !bad.includes(PROFILE_KEY[k])).slice(0, 2).map(([k]) => t.who[k]);
    const no = at.filter(([k, x]) => x >= UNFIT_FROM && !noKey(k) && !good.includes(PROFILE_KEY[k])).slice(-2).map(([k]) => t.who[k]);
    ideal = [yes.length ? tpl(t.ideal, { a: join(yes, t.or) }) : "", no.length ? tpl(t.unfit, { a: join(no, t.or) }) : ""].filter(Boolean).join(" ");
  }
  const list = (cs, ok) => cs.length ? `<h4 class="${ok ? "good" : "bad"}">${esc(ok ? t.good : t.bad)}</h4>
    <ul>${cs.map((c) => `<li data-k="${c}"><span class="k-icon k-icon--sm">${icon(c, 14)}</span><span>${esc(briefLine(c, ok, p))}</span></li>`).join("")}</ul>` : "";
  return `<p class="brief__verdict">${esc(t.verdict[verdictFor(id)])}</p>
    ${ideal ? `<p>${esc(ideal)}</p>` : ""}
    ${list(good, true)}${list(bad, false)}
    ${p.ruido_falta ? `<p class="muted">${esc(noiseGap(p))}</p>` : ""}
    ${mid.length ? `<p class="muted">${esc(tpl(t.mid, { a: join(mid) }))}</p>` : ""}
    ${state.place?.pt ? `<p class="muted">${esc(tpl(t.placeNote, { z: p.nombre, l: state.place.name }))}</p>` : ""}`;
}
// Con sitio, a la izquierda de la ficha y debajo de las categorías del mapa; si no, dentro de la ficha
function renderBrief(html) {
  const el = $("#brief"), t = state.t;
  el.hidden = !state.brief;
  document.body.classList.toggle("has-brief", state.brief);
  if (!state.brief) return;
  el.setAttribute("aria-label", t.brief.title);
  el.innerHTML = `<header><h3 class="eyebrow">${esc(t.brief.title)}</h3>
    <button class="icon-btn icon-btn--sm" id="brief-close" type="button" aria-label="${esc(t.brief.close)}">
      <svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M5 5l10 10M15 5 5 15" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button></header>${html}`;
  $("#brief-close").onclick = () => { state.brief = false; renderCard(); $("#card-close").focus(); };
  placeBrief();
}
function placeBrief() {
  const v = $("#views");
  $("#brief").style.top = `${v.offsetTop + v.offsetHeight + 10}px`;
}

function renderCard() {
  const id = state.selected;
  if (id == null) return;
  const p = props(id), s = state.scores.get(id), t = state.t;
  // El puesto se cuenta entre los barrios que pueden entrar en el top 5
  const pos = state.eligible.indexOf(id) + 1;
  const inCompare = state.compare.includes(id);
  const { active, adds, misses } = contributions(p), out = filteredOut(p);
  const gap = (c) => c === "ruido" && !!p.ruido_falta; // lo medido es un mínimo
  const names = (cs) => cs.map((c) => `<b>${esc(t.criteria[c].name)}</b>`).join(t.tipoWords.and);
  const suma = [...active].sort((a, b) => adds(b) - adds(a)).filter((c) => p[`${c}_norm`] >= 50 && !gap(c)).slice(0, 2);
  const lastra = [...active].sort((a, b) => misses(b) - misses(a)).filter((c) => p[`${c}_norm`] < 50).slice(0, 2);
  const why = [suma.length ? tpl(t.whyAdds, { a: names(suma) }) : "", lastra.length ? tpl(t.whyDrags, { a: names(lastra) }) : ""]
    .filter(Boolean).join(" ");
  const metrics = CRITERIA.map((c) => {
    const crit = t.criteria[c], v = p[`${c}_valor`], n = p[`${c}_norm`], w = state.weights[c];
    return `<li class="metric ${active.includes(c) ? "" : "is-off"}" data-k="${c}">
      <div class="metric__top"><span class="metric__name"><span class="k-icon k-icon--sm">${icon(c, 14)}</span>${esc(crit.name)} ${weightDots(w)}</span>
        <span class="metric__val">${v == null ? esc(t.noData) : `${gap(c) ? "≥ " : ""}${fmt(v, DECIMALS[c])}`} <span class="metric__unit">${v == null ? "" : esc(crit.unit)}</span></span></div>
      <div class="bar" role="img" aria-label="${fmt(n, 0)}/100"><span style="width:${n ?? 0}%"></span><i style="left:${state.meanNorm[c]}%"></i></div>
      <div class="metric__foot">${gap(c) ? `<span class="delta">${esc(t.noiseGapShort)}</span>` : delta(c, v)}<span class="contrib">${active.includes(c)
        ? esc(tpl(t.contrib, { p: fmt(adds(c), 1) })) : esc(t.contribOff)}</span></div>
      ${gap(c) ? `<div class="metric__extra">${esc(noiseGap(p))}</div>` : ""}
      ${c === "alquiler" && v != null ? `<div class="metric__extra">${esc(tpl(t.budgetZone, { e: fmt(rentFor(p), 0), m: state.size }))}${
        state.budget != null ? `<br><b>${esc(tpl(t.budgetZoneM2, { e: fmt(state.budget, 0), m: fmt(state.budget / v, 0) }))}</b>` : ""}</div>` : ""}
    </li>`;
  }).join("");
  // El resumen ya dice qué suma y qué resta: la frase corta solo hace falta si se ha cerrado
  const whyShown = state.brief ? "" : why;
  const brief = briefHtml(id), place = state.place?.pt ? state.place.name : "";
  const airFar = p.aire_dist_estacion_m > AIR_FAR_M;
  const card = $("#card");
  card.hidden = false;
  card.innerHTML = `
    <div class="card__grip" aria-hidden="true"></div>
    <header class="card__head">
      <div><span class="eyebrow">${esc(zoneSub(p))}</span><h2>${esc(p.nombre)}</h2>
        ${place ? `<p class="card__place">${icon("pin", 14)}<span>${esc(tpl(t.placeBelongs, { l: place }))}</span></p>` : ""}</div>
      <button class="icon-btn" id="card-close" type="button" aria-label="${esc(t.close)}">
        <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M5 5l10 10M15 5 5 15" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>
    </header>
    <div class="card__score">
      <div class="scorebox" style="--c:${classColor(s)}"><strong>${fmt(s, 0)}</strong><span>${esc(t.outOf)}</span></div>
      <div class="card__facts">
        <span class="card__label">${esc(t.score)}</span>
        ${pos ? `<span title="${esc(t.rankHint)}">${esc(tpl(hasFilters() ? t.rankFiltered : t.rank, { n: pos, total: state.eligible.length }))}</span>` : ""}
        <span class="muted">${fmt(p.poblacion, 0)} ${esc(t.population.toLowerCase())} · ${fmt(p.densidad_hab_km2, 0)} ${esc(t.density)}</span>
        ${cpText(id) ? `<span class="muted">${esc(cpText(id))}</span>` : ""}
      </div>
    </div>
    <div class="card__stack">${stackBar(id)}</div>
    ${out ? `<p class="note">${esc(t[out])}</p>` : ""}
    ${whyShown ? `<p class="why">${whyShown}</p>` : ""}
    <section class="brief brief--inline"><h3 class="eyebrow">${esc(t.brief.title)}</h3>${brief}</section>
    ${p.baja_densidad ? `<p class="note">${esc(t.lowDensity)}</p>` : ""}
    <h3 class="eyebrow">${esc(t.whyTitle)}</h3>
    <ul class="metrics">${metrics}</ul>
    <p class="fine">${esc(t.whyHint)}${airFar ? ` ${esc(tpl(t.airNote, { d: fmt(p.aire_dist_estacion_m, 0) }))}` : ""}</p>
    ${transitSection(id)}
    ${servicesSection(p)}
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
  renderBrief(brief);
  $("#card-close").onclick = () => select(null);
  $("#card-compare").onclick = () => toggleCompare(id);
  $("#card-share").onclick = share;
  card.querySelectorAll("[data-open]").forEach((b) => { b.onclick = () => select(b.dataset.open, true); });
  const tb = $("#card-tipo");
  if (tb) tb.onclick = () => { state.picks = []; state.part = ""; state.view = "tipo"; rankView(); renderViews(); paint(); writeHash(); };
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
  writeHash(); renderCompare(); renderCard(); renderTopbar();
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
    <thead><tr><td></td>${ids.map((id) => {
      const p = props(id);
      return `<th scope="col"><button type="button" class="compare__name" data-open="${id}">${esc(p.nombre)}</button>
        <small>${esc(zoneSub(p))}</small>
        <button type="button" class="icon-btn icon-btn--sm" data-remove="${id}" aria-label="${esc(t.compareRemove)}">
          <svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M5 5l10 10M15 5 5 15" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button></th>`;
    }).join("")}</tr></thead>
    <tbody>
      <tr class="compare__score" data-k="score"><th scope="row"><span class="k-icon k-icon--sm">${icon("score", 14)}</span>${esc(t.score)}</th>${ids.map((id) => {
        const s = state.scores.get(id);
        return cell(s, s === sBest, `<span class="cmp"><b class="cmp__val">${fmt(s, 0)}</b>${stackBar(id)}</span>`);
      }).join("")}</tr>
      ${CRITERIA.map((c) => {
        const best = bestOf(ids.map((id) => props(id)[`${c}_norm`]));
        return `<tr data-k="${c}"><th scope="row"><span class="k-icon k-icon--sm">${icon(c, 14)}</span>${esc(t.criteria[c].name)}<small>${esc(t.criteria[c].unit)}</small></th>${ids.map((id) => {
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
  recompute(); paint(); renderTop5(); renderScatter(); renderCompare(); markProfile(); markFilters(); writeHash();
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
  $("#credits").innerHTML = CREDITS;
  $("#updated").textContent = state.meta.generado ? tpl(state.t.updated, { d: fmtDate(state.meta.generado) }) : "";
  $("#demo-banner").textContent = state.t.demoBanner;
  document.title = `${state.t.title} · ${state.t.city}`;
  map?.getCanvas().setAttribute("aria-label", state.t.mapLabel);
  $("#locate").innerHTML = icon("locate", 17);
  $("#locate").setAttribute("aria-label", state.t.locate);
  $("#locate").title = state.t.locate;
  renderProfiles(); renderWeights(); renderFilters(); renderViews(); update();
}

function openResults(open) { $("#results-toggle").setAttribute("aria-expanded", open); $("#results-body").hidden = !open; }
function initResults() {
  $("#results-toggle").onclick = () => openResults($("#results-body").hidden);
  $("#top5-more").onclick = () => { state.expanded = !state.expanded; renderTop5(); if (!state.expanded) $("#top5").scrollTop = 0; };
  $("#results-where").onchange = (e) => setWhere(e.target.value);
  $("#results-parts").onclick = (e) => {
    const b = e.target.closest("[data-part]");
    if (!b) return;
    state.part = b.dataset.part;
    showView();
    $("#results-parts").querySelector(`[data-part="${state.part}"]`)?.focus();
  };
  if (!isMobile() && $("#map").clientWidth < CARD_SIDE_MIN_W) openResults(false); // en un mapa estrecho taparía casi todo
  new IntersectionObserver(([e]) => { resultsVisible = e.isIntersecting; renderTopbar(); }).observe($("#results"));
  $("#topbar").onclick = () => $("#results").scrollIntoView({ behavior: "smooth", block: "center" });
  $("#explore").addEventListener("toggle", () => renderScatter()); // cerrado no tiene ancho que medir
}

// Bienvenida: hasta tres prioridades → «mucho», el resto «poco»
const INTRO_MAX = 3;
function initIntro() {
  const dlg = $("#intro"), box = $("#intro-tiles");
  let picked = [];
  const draw = () => {
    box.innerHTML = CRITERIA.map((c) => `<button type="button" class="tile" data-k="${c}" data-tile="${c}" aria-pressed="${picked.includes(c)}"
      ${!picked.includes(c) && picked.length >= INTRO_MAX ? "disabled" : ""}><span class="k-icon k-icon--lg">${icon(c, 22)}</span>${esc(state.t.introTiles[c])}</button>`).join("");
    $("#intro-go").disabled = !picked.length;
  };
  box.onclick = (e) => {
    const c = e.target.closest("[data-tile]")?.dataset.tile;
    if (!c) return;
    picked = picked.includes(c) ? picked.filter((x) => x !== c) : [...picked, c];
    draw();
    box.querySelector(`[data-tile="${c}"]`).focus();
  };
  $("#intro-open").onclick = () => { picked = []; draw(); dlg.showModal(); };
  dlg.onclick = (e) => { if (e.target === dlg) dlg.close("skip"); };
  dlg.onclose = () => {
    localSet("intro", "1");
    if (dlg.returnValue !== "go" || !picked.length) return;
    state.weights = Object.fromEntries(CRITERIA.map((c) => [c, picked.includes(c) ? 3 : 1]));
    select(null); renderWeights(); update();
  };
  draw();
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
  state.servMean = Object.fromEntries(PARTS.servicios.map((c) => {
    const v = data.features.map((f) => f.properties[`serv_${c}`]).filter((x) => x != null);
    return [c, v.length ? v.reduce((a, b) => a + b, 0) / v.length : null];
  }));
  $("#demo-banner").hidden = !meta.demo;
  const firstVisit = !location.hash && !localGet("intro");
  const openId = readHash();
  initMap();
  initSearch();
  renderAll();
  new ResizeObserver(placeBrief).observe($("#views"));
  if (openId) { select(openId, false, state.place); map.once("idle", () => flyTo(openId)); }

  getJSON("data/transporte.json").then((j) => {
    state.transit = j;
    if (state.view === "transporte") { rankView(); paint(); renderTop5(); }
    if (state.selected != null) renderCard();
  }).catch(() => { /* sin el fichero, la ficha solo enseña el total de salidas */ });
  getJSON("data/lugares.json").then(({ lugares }) => {
    state.lugares = lugares.filter(([, id]) => state.byId.has(id))
      .map(([name, id, lon, lat]) => ({ name, id, pt: [lon, lat], key: placeKey(name) }));
    if (!state.place) return;
    const l = state.lugares.find((x) => x.name === state.place.name && x.id === state.selected);
    state.place = l || null;
    if (l) dropPin(l.pt, l.name, l.name);
    writeHash(); renderCard();
  }).catch(() => { state.place = null; /* sin el fichero, las urbanizaciones se buscan con Photon */ });
  getJSON("data/codigos-postales.json").then(({ cp }) => {
    state.cps = cp;
    for (const [code, zones] of Object.entries(cp)) {
      for (const id of zones) state.zoneCps.set(id, [...(state.zoneCps.get(id) || []), code]);
    }
    if (state.selected != null) renderCard();
  }).catch(() => { /* sin el fichero, los códigos postales se buscan como texto */ });

  initResults();
  initIntro();
  if (firstVisit) $("#intro").showModal();

  $("#lang-toggle").onclick = async () => {
    state.lang = state.lang === "es" ? "en" : "es";
    state.t = await loadLang(state.lang);
    renderAll(); initIntro();
  };
  $("#compare-clear").onclick = () => { state.compare = []; writeHash(); renderCompare(); renderCard(); renderTopbar(); };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.selected != null && document.activeElement !== $("#search")) select(null);
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => location.reload());
}

main();
