# ¿Dónde vivir?

Mapa interactivo que puntúa los **131 barrios de Madrid** según lo que le importa a cada persona: precio del alquiler, calidad del aire, transporte público, ruido, zonas verdes y servicios. Mueves la importancia de cada criterio y el mapa se recolorea al momento, con un top 5, una ficha por barrio y un comparador.

> Estado: en construcción. La web funciona con **datos de prueba** hasta que el pipeline descargue los datos reales.

## Cómo funciona

```
Fuentes abiertas ──► pipeline/download.py ─┐
OpenStreetMap ─────► pipeline/osm.py ──────┼─► pipeline/build.py ──► web/data/barrios.geojson ──► web/ (MapLibre)
                                           │         │
                                           │         └──► data/processed/indicadores_barrios.csv ──► notebooks/
```

- **Datos estáticos precalculados.** Python une todas las fuentes por barrio una sola vez; la web es estática (sin servidor) y calcula la puntuación en el navegador.
- **Un indicador por criterio**, llevado a una escala de 0 a 100 (100 = mejor) tras recortar los valores extremos a los percentiles 5 y 95.
- **Puntuación** = media ponderada con la importancia que elige cada persona (0 a 3). La misma fórmula está en `pipeline/normalize.py` y en `web/app.js`.

| Criterio | Indicador | Fuente |
|---|---|---|
| Alquiler | Mediana €/m² al mes, de sección censal a barrio | SERPAVI (Ministerio de Vivienda) |
| Aire | Media anual de NO₂ interpolada (IDW) entre estaciones | Ayuntamiento de Madrid |
| Transporte | Salidas por hora en hora punta de paradas a < 500 m (bus) o < 800 m (metro, cercanías), por km² | GTFS del CRTM y EMT |
| Ruido | % de superficie con Lden ≥ 65 dB | Mapa Estratégico de Ruido 2021 |
| Zonas verdes | m² de parque por habitante (dentro o a < 300 m) | OpenStreetMap + padrón |
| Servicios | Supermercados, farmacias, centros de salud, colegios y mercados por 1.000 hab. | OpenStreetMap + padrón |

URLs, formatos y licencias de cada fuente: [`pipeline/sources.yaml`](pipeline/sources.yaml).

## Estructura

```
pipeline/      descarga y cálculo de indicadores (Python)
notebooks/     análisis exploratorio
web/           mapa interactivo (HTML + JS + MapLibre, sin build)
tests/         pruebas del pipeline con datos sintéticos
scripts/       utilidades (datos de prueba para la web)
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
python pipeline/osm.py        # OpenStreetMap → data/raw/osm/
python pipeline/build.py      # indicadores → web/data/ y data/processed/
python -m pytest -q tests
```

También se puede lanzar desde GitHub: **Actions → Datos → Run workflow**. Descarga todo, calcula los indicadores y sube `web/data/` a la rama.

### Alquiler: paso manual pendiente

La web del Ministerio no permite fijar todavía una URL de descarga automática. `download.py` lista los enlaces que encuentra en la página (`data/raw/manifest.json`). Hasta automatizarlo, hay que dejar en `data/raw/`:

- `alquiler_serpavi/alquiler_secciones.csv` con columnas `cusec`, `mediana_eur_m2`, `n_viviendas`
- `secciones_censales/secciones.geojson` con la columna `cusec`

Sin ellos, el resto de criterios se calcula igual y el alquiler aparece como «Sin datos».

## Publicación

Web estática: en Vercel o Cloudflare Pages basta con indicar `web` como directorio raíz, sin comando de build.

## Licencias y atribución

- Código: MIT.
- Datos: © Ayuntamiento de Madrid (CC BY 4.0), Ministerio de Vivienda y Agenda Urbana, Consorcio Regional de Transportes de Madrid (*Powered by CRTM*), EMT Madrid, © colaboradores de OpenStreetMap (ODbL). Mapa base: OpenFreeMap / OpenMapTiles.
