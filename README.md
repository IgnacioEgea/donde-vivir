# ¿Dónde vivir?

Mapa interactivo que puntúa los **131 barrios de la capital y los 178 municipios de la Comunidad de Madrid** según lo que le importa a cada persona: precio del alquiler, calidad del aire, transporte público, ruido, zonas verdes y servicios. Mueves la importancia de cada criterio y el mapa se recolorea al momento, con un top 5, una ficha por zona y un comparador.

**[Ver la web → donde-vivir.vercel.app](https://donde-vivir.vercel.app)**

![Mapa de la Comunidad de Madrid coloreado según el encaje de cada barrio y municipio, con el panel de preferencias y el top 5](docs/capturas/mapa.png)

| Ficha y comparador | Búsqueda por código postal |
|---|---|
| ![Ficha de Móstoles y comparador con Getafe, con un color por criterio](docs/capturas/ficha-comparador.png) | ![Zonas del código postal 28013 marcadas en el mapa](docs/capturas/codigo-postal.png) |

| Varias categorías a la vez y presupuesto | Los 30 mejores, modo oscuro |
|---|---|
| ![Mapa con aire y transporte elegidos y las 5 mejores zonas con un presupuesto de 900 €](docs/capturas/categorias.png) | ![Lista de las 30 zonas con más restaurantes, en modo oscuro](docs/capturas/top30-oscuro.png) |

| Zonas verdes, modo oscuro, en inglés | Móvil |
|---|---|
| ![Mapa coloreado por zonas verdes, en inglés y modo oscuro](docs/capturas/oscuro-ingles.png) | ![Vista en móvil](docs/capturas/movil.png) |

## Qué puedes hacer

- **Elegir qué te importa**: seis criterios con cuatro niveles (nada, poco, bastante, mucho), o empezar por un perfil (ahorrar, familia, sin coche, tranquilidad…).
- **Responder a una pregunta y ya**: la bienvenida pide hasta tres prioridades y pone los pesos por ti.
- **Poner tu presupuesto de alquiler** y ver cuántos metros te da en cada zona (el barrio de Salamanca frente a Colmenarejo, por ejemplo), y buscar en toda la Comunidad, la capital u otros municipios.
- **Ver el mapa recolorearse** al momento, por quintiles de encaje, con tus 5 barrios numerados. Las zonas casi sin viviendas (< 500 hab/km²) aparecen rayadas y no entran en el top 5.
- **Buscar tu código postal**: enseña qué barrios o municipios reparte y los marca en el mapa.
- **Buscar tu calle** (con [Photon](https://photon.komoot.io), sobre OpenStreetMap) o usar tu ubicación: pone un pin y abre la ficha de la zona donde cae.
- **Abrir la ficha de un barrio**: nota de 0 a 100, puesto, y el valor real de cada criterio frente a la media de Madrid.
- **Elegir una o varias categorías sobre el mapa** y ver al momento las 5 mejores zonas, ampliables a 30. Transporte y servicios se abren por partes: metro, Cercanías, colegios, restaurantes…
- **Saber cómo te mueves y qué tienes a pie**: líneas, estaciones, conexiones directas con los intercambiadores y servicios y ocio de cada zona.
- **Ver por qué un barrio tiene su nota**: una barra apilada con un color por criterio enseña cuántos puntos aporta cada uno con tus pesos.
- **Explorar los tipos de barrio** (k-means sobre los seis criterios) y los barrios más parecidos a cada uno.
- **Cruzar encaje y un criterio** en un gráfico de dispersión enlazado al mapa.
- **Comparar** hasta 3 barrios lado a lado.
- **Compartir** el resultado: los pesos, los filtros, el barrio abierto y el comparador viajan en el enlace.
- **Leer la [metodología](web/metodologia.html)**: indicadores, fuentes, licencias y limitaciones.
- **Leer el [caso de estudio](https://donde-vivir.vercel.app/sobre.html)**: proceso, decisiones de diseño y retos de datos.
- **Abrir el [notebook de análisis](notebooks/01_eda_barrios.ipynb)**: distribuciones, correlaciones, robustez del top 5 y clustering.
- En **español e inglés**, con modo claro y oscuro.

## Cómo funciona

```
Fuentes abiertas ──► pipeline/download.py ─┐
OpenStreetMap ─────► pipeline/osm.py ──────┼─► pipeline/build.py ──► web/data/barrios.geojson ──► web/ (MapLibre)
                                           │         │
                                           │         └──► data/processed/indicadores_barrios.csv ──► notebooks/
```

- **Por secciones censales.** Cada indicador se calcula en las 4.417 secciones censales de la Comunidad y se agrega a cada barrio o municipio con una media ponderada por población (INE), para que describa dónde vive la gente y no el término entero.
- **Datos estáticos precalculados.** Python une todas las fuentes una sola vez; la web es estática (sin servidor) y calcula la puntuación en el navegador.
- **Un indicador por criterio**, llevado a una escala de 0 a 100 (100 = mejor) tras recortar los valores extremos a los percentiles 5 y 95.
- **Puntuación** = (Σ peso·√nota / Σ peso)², con la importancia que elige cada persona (0 a 3). Castiga los puntos flacos: con una media normal, pueblos sin apenas transporte ni servicios salían arriba solo por aire y verde. La misma fórmula está en `pipeline/normalize.py` y en `web/app.js`.

| Criterio | Indicador | Fuente |
|---|---|---|
| Alquiler | Mediana €/m² al mes (2024) por sección censal | SERPAVI (Ministerio de Vivienda) |
| Aire | Media anual de NO₂ interpolada (IDW) entre estaciones | Ayuntamiento de Madrid y Red de la Comunidad |
| Transporte | Salidas por hora en hora punta de paradas a < 500 m (bus) o < 800 m (metro, metro ligero, cercanías) del suelo residencial | GTFS del CRTM y EMT |
| Ruido | % de suelo residencial con Lden ≥ 65 dB | MER 2021 del Ayuntamiento; fuera de la capital, MER del MITECO de carreteras, ferrocarriles y aeropuertos (paso manual) |
| Zonas verdes | % de parque, bosque y monte en el kilómetro que rodea la casa | OpenStreetMap |
| Ocio y servicios | Día a día (súper, farmacia, salud, colegios, infantiles, mercados) y ocio (restaurantes, bares, cultura, deporte) a < 1 km de casa; centros comerciales a < 3 km | OpenStreetMap |

Los **códigos postales** (`scripts/build_codigos_postales.py` → `web/data/codigos-postales.json`) salen del callejero oficial del Ayuntamiento en la capital y de GeoNames, contrastado con OpenStreetMap, en el resto. Tienen su propio flujo en Actions porque casi nunca cambian.

Las **urbanizaciones y zonas con nombre** (`scripts/build_lugares.py` → `web/data/lugares.json`) salen de OpenStreetMap: el buscador las sitúa y abre la ficha del barrio o municipio al que pertenecen. También tienen su propio flujo.

URLs, formatos y licencias de cada fuente: [`pipeline/sources.yaml`](pipeline/sources.yaml).

## Estructura

```
pipeline/      descarga y cálculo de indicadores (Python)
notebooks/     análisis exploratorio (ya ejecutado; lee web/data/barrios.geojson)
web/           mapa interactivo (HTML + JS + MapLibre, sin build)
tests/         pruebas del pipeline con datos sintéticos
scripts/       códigos postales y utilidades (datos de prueba para la web)
.github/       GitHub Actions: tests y actualización de datos
```

## Uso

### Ver la web en local

```bash
cd web && python -m http.server 8000
# http://localhost:8000
```

Si no existe `web/data/barrios.geojson`, la web carga `barrios-demo.geojson` (datos inventados) y lo avisa con un banner.

### Generar los datos

```bash
pip install -r pipeline/requirements.txt
python pipeline/download.py   # fuentes oficiales → data/raw/
python pipeline/osm.py        # OpenStreetMap (extracto de Geofabrik + osmium-tool) → data/raw/osm/
python pipeline/build.py      # indicadores → web/data/ y data/processed/
python -m pytest -q tests
```

También se puede lanzar desde GitHub: **Actions → Datos → Run workflow**. Descarga todo, calcula los indicadores y sube `web/data/` a la rama.

### Alquiler: paso manual

La web del Ministerio rechaza las descargas automáticas. Para actualizar el alquiler, baja a mano de la [página del SERPAVI](https://www.mivau.gob.es/vivienda/alquila-bien-es-tu-derecho/serpavi) la base de datos en Excel y el zip de secciones censales, y ejecuta:

```bash
python pipeline/prepare_serpavi.py "ruta/al/bd_SERPAVI.xlsx" "ruta/a/SECC_CE_INE.zip"
```

Genera `data/external/serpavi_cm_secciones.csv`, `serpavi_cm_municipios.csv` y `secciones_cm.geojson` (versionados, ~4 MB). Datos actuales: año 2024, 4.360 secciones de la Comunidad con dato.

### Ruido fuera de la capital: paso manual

La web del MITECO pide resolver un reto anti-robots para descargar los mapas estratégicos de ruido. Baja de la [página de los MER](https://www.miteco.gob.es/es/cartografia-y-sig/ide/descargas/calidad-y-evaluacion-ambiental/mer.html) los shapefiles Lden de carreteras, líneas ferroviarias y aeropuertos (el de aglomeraciones se ignora: solo cubre algunas ciudades) a una carpeta y ejecuta:

```bash
python pipeline/prepare_ruido_mer.py ruta/a/la/carpeta
```

Genera `data/external/ruido_mer_cm.geojson` con las zonas de 65 dB o más recortadas a la Comunidad.

## Publicación

Publicada en Vercel: **https://donde-vivir.vercel.app**. Es una web estática: el proyecto usa `web` como directorio raíz, sin comando de build, y cada push a `main` despliega solo.

## Licencias y atribución

- Código: MIT.
- Datos: © Ayuntamiento de Madrid (CC BY 4.0), © Comunidad de Madrid (CC BY 4.0), INE, MITECO, Ministerio de Vivienda y Agenda Urbana, Consorcio Regional de Transportes de Madrid (*Powered by CRTM*), EMT Madrid, © colaboradores de OpenStreetMap (ODbL). Mapa base: OpenFreeMap / OpenMapTiles.

## Analítica

La web usa [GoatCounter](https://www.goatcounter.com) (sin cookies, sin datos personales) para contar visitas y qué funciones se usan: pesos, perfiles, ficha, top 5, comparador, buscador, vista por criterio, idioma… Todo está en [`web/analytics.js`](web/analytics.js), que escucha la página sin tocar `app.js`. Solo cuenta en `donde-vivir.vercel.app`; en local y en vistas previas los eventos salen en la consola. Abre la web con `?yo=1` para que tus propias visitas no cuenten (`?yo=0` lo deshace).
