"""Pruebas del pipeline con datos sintéticos (no necesitan conexión)."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import build  # noqa: E402
import indicators as ind  # noqa: E402
from normalize import CRITERIOS, normalize, score  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
X0, Y0 = 440000, 4474000  # centro de Madrid en EPSG:25830


# --------------------------------------------------------------------- unidades

def test_normalize_inverts_and_clips():
    s = pd.Series([1, 2, 3, 4, 100])
    up = normalize(s, True, 0, 0.75)
    assert up.iloc[0] == 0 and up.iloc[-1] == 100 and up.iloc[3] == 100
    down = normalize(s, False, 0, 1)
    assert down.iloc[0] == 100 and down.iloc[-1] == 0


def test_normalize_constant_and_nan():
    out = normalize(pd.Series([5, 5, np.nan]), True)
    assert out.iloc[0] == 50 and np.isnan(out.iloc[2])


def test_score_weights_and_missing():
    df = pd.DataFrame({"alquiler": [100, 0], "aire": [0, np.nan]})
    # (3·√100 + 1·√0) / 4 = 7,5 → 7,5² = 56,2: por debajo de la media normal (75)
    assert score(df, {"alquiler": 3, "aire": 1}).tolist() == [56.2, 0.0]
    assert score(df, {}).tolist() == [25.0, 0.0]  # sin pesos = pesos iguales


def test_score_castiga_los_extremos():
    """Dos zonas con la misma media: gana la equilibrada, no la que solo destaca en aire y verde."""
    df = pd.DataFrame({"aire": [100, 55], "verde": [100, 55], "transporte": [10, 50], "servicios": [2, 52]})
    s = score(df, {})
    assert s[1] == pytest.approx(53, abs=0.5) and s[0] < 45


def test_normalize_raiz():
    v = pd.Series([0.0, 25.0, 100.0])
    out = normalize(v, True, lower_q=0, upper_q=1, raiz=True)
    assert out.tolist() == [0.0, 50.0, 100.0]


def test_detalle_transporte(tmp_path):
    """Un tren cada 30 min desde el pueblo hasta Atocha (20 min) y un bus que no llega a ningún nodo."""
    import transporte_detalle as td
    cal = ("service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
           "LAB,1,1,1,1,1,0,0,20261101,20261231\n")
    lon, lat = td.NODOS["Atocha"]
    def gtfs(folder, tipo, linea, color, paradas, horas):
        (tmp_path / folder).mkdir()
        with zipfile.ZipFile(tmp_path / folder / "g.zip", "w") as z:
            z.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\n" + "".join(f"{i},{n},{y},{x}\n" for i, n, y, x in paradas))
            z.writestr("routes.txt", f"route_id,route_type,route_short_name,route_color\nr,{tipo},{linea},{color}\n")
            z.writestr("trips.txt", "route_id,service_id,trip_id\n" + "".join(f"r,LAB,t{k}\n" for k in range(len(horas))))
            z.writestr("calendar.txt", cal)
            z.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + "".join(
                f"t{k},{h}:{m + 20 * j:02d}:00,{h}:{m + 20 * j:02d}:00,{pa[0]},{j}\n" for k, (h, m) in enumerate(horas) for j, pa in enumerate(paradas)))
    gtfs("gtfs_cercanias", 2, "C5", "FFCC00", [("p", "PUEBLO", 40.30, -3.90), ("a", "ATOCHA", lat, lon)],
         [("07", 0), ("07", 30), ("08", 0), ("08", 30)])
    gtfs("gtfs_interurbanos", 3, "999", "", [("b", "Plaza", 40.30, -3.90)], [("07", 10), ("08", 10)])
    pt = gpd.GeoSeries([Point(-3.90, 40.30), Point(-3.5, 40.0)], crs=4326).to_crs(ind.CRS_M)
    S = gpd.GeoDataFrame({"barrio_id": ["s1", "s2"], "punto": pt.to_numpy()}, geometry=pt.to_numpy(), crs=ind.CRS_M)
    out = td.detalle(S, tmp_path, pd.Series({"s1": "m1", "s2": "m1"}), pd.Series({"s1": 800.0, "s2": 200.0}))
    z = out["zonas"]["m1"]
    assert z["salidas"] == {"cercanias": 1.6, "interurbano": 0.8}  # 2 y 1 por hora, para el 80 % de los vecinos
    assert z["lineas"] == {"cercanias": ["C-5"], "interurbano": ["999"]}
    assert z["estaciones"] == [["Pueblo", "cercanias"]] and z["tren_a_pie"] == 80
    assert z["directo"] == [["Atocha", "C-5", "cercanias", 20]]
    assert out["colores"] == {"cercanias": {"C-5": "#FFCC00"}}


def test_idw_exact_at_station():
    st = gpd.GeoDataFrame({"estacion": ["a", "b"]},
                          geometry=[Point(0, 0), Point(1000, 0)], crs=ind.CRS_M)
    vals = pd.Series({"a": 10.0, "b": 30.0})
    v, d = ind.idw(gpd.GeoSeries([Point(0, 0), Point(500, 0)]), st, vals)
    assert v[0] == pytest.approx(10, abs=0.01) and v[1] == pytest.approx(20)
    assert d[1] == pytest.approx(500)


# --------------------------------------------------------- datos sintéticos

def write_gtfs(path: Path, stop_xy, route_type: int, trips_per_hour: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    lonlat = gpd.GeoSeries([Point(*stop_xy)], crs=ind.CRS_M).to_crs(4326).iloc[0]
    trips = [f"t{i}" for i in range(trips_per_hour * 2)]
    files = {
        "stops.txt": f"stop_id,stop_name,stop_lat,stop_lon\ns1,Parada,{lonlat.y},{lonlat.x}\n",
        "routes.txt": f"route_id,route_type\nr1,{route_type}\n",
        "trips.txt": "route_id,service_id,trip_id\n" + "".join(f"r1,LAB,{t}\n" for t in trips),
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                        "LAB,1,1,1,1,1,0,0,20261101,20261231\n",
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + "".join(
            f"{t},07:{(i * 120 // len(trips)) % 60:02d}:00,{7 + i * 2 // len(trips):02d}:{(i * 120 // len(trips)) % 60:02d}:00,s1,1\n"
            for i, t in enumerate(trips)),
    }
    with zipfile.ZipFile(path, "w") as z:
        for name, txt in files.items():
            z.writestr(name, txt)


@pytest.fixture
def raw(tmp_path, monkeypatch):
    r = tmp_path / "raw"
    # 4 barrios de 1 km² en cuadrícula
    cells = [box(X0 + i * 1000, Y0 + j * 1000, X0 + (i + 1) * 1000, Y0 + (j + 1) * 1000)
             for j in range(2) for i in range(2)]
    (r / "barrios").mkdir(parents=True)
    gpd.GeoDataFrame({"COD_BAR": ["011", "012", "021", "022"],
                      "NOMBRE": ["PALACIO", "EMBAJADORES", "IMPERIAL", "ACACIAS"],
                      "NOMDIS": ["CENTRO", "CENTRO", "ARGANZUELA", "ARGANZUELA"]},
                     geometry=cells, crs=ind.CRS_M).to_file(r / "barrios" / "Barrios.shp")

    # Aire: dos estaciones con NO₂ constante 20 y 40
    (r / "aire_estaciones").mkdir()
    st_ll = gpd.GeoSeries([Point(X0 + 500, Y0 + 500), Point(X0 + 1500, Y0 + 1500)], crs=ind.CRS_M).to_crs(4326)
    pd.DataFrame({"CODIGO_CORTO": [4, 8], "LONGITUD": st_ll.x, "LATITUD": st_ll.y}).to_csv(
        r / "aire_estaciones" / "est.csv", sep=";", index=False)
    (r / "aire_horario").mkdir()
    rows = []
    for est, v in ((4, 20.0), (8, 40.0)):
        row = {"PROVINCIA": 28, "MUNICIPIO": 79, "ESTACION": est, "MAGNITUD": 8,
               "PUNTO_MUESTREO": f"28079{est:03d}_8_8", "ANO": 2026, "MES": 10, "DIA": 1}
        for h in range(1, 25):
            row[f"H{h:02d}"], row[f"V{h:02d}"] = v, "V"
        rows.append(row)
    pd.DataFrame(rows).to_csv(r / "aire_horario" / "horario.csv", sep=";", index=False)

    # Transporte: metro con 20 salidas/h en el barrio 011, bus con 6/h en el 022
    write_gtfs(r / "gtfs_metro" / "metro.zip", (X0 + 500, Y0 + 500), 1, 20)
    write_gtfs(r / "gtfs_emt" / "emt.zip", (X0 + 1500, Y0 + 1500), 3, 6)

    # Verde: un parque de 200 × 200 m en el barrio 011
    (r / "osm").mkdir()
    gpd.GeoDataFrame({"name": ["Parque"]}, geometry=[box(X0 + 100, Y0 + 100, X0 + 300, Y0 + 300)],
                     crs=ind.CRS_M).to_crs(4326).to_file(r / "osm" / "verde.geojson", driver="GeoJSON")
    gpd.GeoDataFrame({"name": ["Súper"]}, geometry=[Point(X0 + 1500, Y0 + 500)],
                     crs=ind.CRS_M).to_crs(4326).to_file(r / "osm" / "supermercados.geojson", driver="GeoJSON")

    # Ruido: ráster de 10 m, mitad izquierda a 70 dB y derecha a 50 dB
    import rasterio
    from rasterio.transform import from_origin
    (r / "ruido").mkdir()
    arr = np.full((200, 200), 50, dtype="float32")
    arr[:, :100] = 70
    with rasterio.open(r / "ruido" / "MER2021_Lden.tif", "w", driver="GTiff", height=200, width=200,
                       count=1, dtype="float32", crs="EPSG:25830",
                       transform=from_origin(X0, Y0 + 2000, 10, 10), nodata=-9999) as dst:
        dst.write(arr, 1)

    # Ruido fuera de la capital: mapa del MITECO con una franja de 65-70 dB que
    # cubre la mitad sur del municipio de prueba
    (r / "ruido_mer").mkdir()
    gpd.GeoDataFrame({"Rango": ["65-70", "55-60"]},
                     geometry=[box(X0 + 2000, Y0, X0 + 3000, Y0 + 1000), box(X0 + 2000, Y0 + 1000, X0 + 3000, Y0 + 2000)],
                     crs=ind.CRS_M).to_crs(4326).to_file(r / "ruido_mer" / "carreteras_lden.geojson", driver="GeoJSON")

    # Secciones censales: una por barrio de la capital y dos en un municipio vecino
    ext = tmp_path / "external"
    ext.mkdir()
    secs = [("2807901001", "28079", "2807901", "Madrid", cells[0]),
            ("2807901002", "28079", "2807901", "Madrid", cells[1]),
            ("2807902001", "28079", "2807902", "Madrid", cells[2]),
            ("2807902002", "28079", "2807902", "Madrid", cells[3]),
            ("2800501001", "28005", "2800501", "Alcalá de Henares", box(X0 + 2000, Y0, X0 + 3000, Y0 + 1000)),
            ("2800501002", "28005", "2800501", "Alcalá de Henares", box(X0 + 2000, Y0 + 1000, X0 + 3000, Y0 + 2000))]
    gpd.GeoDataFrame({"cusec": [x[0] for x in secs], "cumun": [x[1] for x in secs],
                      "cudis": [x[2] for x in secs], "nmun": [x[3] for x in secs]},
                     geometry=[x[4] for x in secs], crs=ind.CRS_M).to_crs(4326).to_file(
        ext / "secciones_cm.geojson", driver="GeoJSON")
    # Población INE (formato tabla 31105). 2800501003 es nueva desde 2021: se reparte en su distrito
    (r / "poblacion_secciones").mkdir()
    pob = {"2807901001": 2000, "2807901002": 1500, "2807902001": 1800, "2807902002": 1200,
           "2800501001": 900, "2800501002": 100, "2800501003": 500}
    lines = ["Municipios;Distritos;Secciones;Indicadores demográficos;Periodo;Total"]
    for c, v in pob.items():
        for anio, f in (("2024", 1), ("2023", 0.5)):
            lines.append(f"{c[:5]} X;{c[:7]} X distrito;{c} X sección;Población;{anio};{int(v * f):,}".replace(",", "."))
            lines.append(f"{c[:5]} X;{c[:7]} X distrito;{c} X sección;Edad media de la población;{anio};42,5")
    (r / "poblacion_secciones" / "31105.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Suelo residencial: solo la mitad sur de la sección 2800501002
    gpd.GeoDataFrame({"name": ["Urbanización"]}, geometry=[box(X0 + 2000, Y0 + 1000, X0 + 3000, Y0 + 1100)],
                     crs=ind.CRS_M).to_crs(4326).to_file(r / "osm" / "residencial.geojson", driver="GeoJSON")

    monkeypatch.setattr(build, "COBERTURA_MINIMA", 0)  # el alquiler falta a propósito
    monkeypatch.setattr(build, "RAW", r)
    monkeypatch.setattr(build, "PROCESSED", tmp_path / "processed")
    monkeypatch.setattr(build, "WEB", tmp_path / "web")
    return tmp_path


def test_build_end_to_end(raw):
    assert build.main() == 0
    df = pd.read_csv(raw / "processed" / "indicadores_barrios.csv", dtype={"barrio_id": str}).set_index("barrio_id")
    # Ruido: barrios de la columna izquierda al 100 %, derecha al 0 %
    assert df.loc["011", "ruido_valor"] == pytest.approx(100) and df.loc["012", "ruido_valor"] == pytest.approx(0)
    # Aire: el barrio con la estación limpia es el mejor
    assert df.loc["011", "aire_valor"] < df.loc["022", "aire_valor"]
    assert df["aire_norm"].idxmax() == "011"
    # Transporte: 20 salidas/h de metro alcanzan el barrio 011 (y vecinos a < 800 m)
    assert df.loc["011", "transporte_valor"] >= 20 and df.loc["m28005", "transporte_valor"] == 0
    # Verde: 40.000 m² de parque en 011
    assert df.loc["011", "verde_valor"] > df.loc["022", "verde_valor"]
    # … a menos de 1 km de su centro: 0,04 km² de los 3,14 km² del círculo
    assert df.loc["011", "verde_valor"] == pytest.approx(1.3, abs=0.05)
    # Detalle de transporte para la ficha
    det = json.loads((raw / "web" / "transporte.json").read_text())
    assert "metro" in det["zonas"]["011"]["salidas"] and "bus" in det["zonas"]["022"]["salidas"]
    # Alquiler sin datos: todo NaN, pero el resto sigue
    assert df["alquiler_valor"].isna().all()
    # Comunidad: 4 barrios + 1 municipio, con nombre y tipo de zona
    assert df.loc["m28005", "nombre"] == "Alcalá de Henares" and df.loc["m28005", "tipo_zona"] == "municipio"
    assert df.loc["011", "tipo_zona"] == "barrio"
    # Población: la sección nueva (500) se reparte en su distrito → 1.500 en el municipio
    assert df.loc["m28005", "poblacion"] == pytest.approx(1500)
    assert df.loc["011", "poblacion"] == pytest.approx(2000)
    # Ruido MITECO: la sección sur (≥65 dB) pesa mucho más que la norte
    assert 50 < df.loc["m28005", "ruido_valor"] < 100
    # Densidad residencial: la sección norte (150 hab.) solo tiene 0,1 km² residencial
    assert df.loc["m28005", "densidad_hab_km2"] == pytest.approx((1350 * 1350 + 150 * 1500) / 1500, abs=1)
    assert df.loc["m28005", "ruido_valor"] == pytest.approx(90, abs=0.5)
    gj = json.loads((raw / "web" / "barrios.geojson").read_text())
    assert len(gj["features"]) == 5 and gj["features"][0]["properties"]["nombre"]
    meta = json.loads((raw / "web" / "meta.json").read_text())
    assert set(meta["medias"]) == {"alquiler", "aire", "transporte", "ruido", "verde", "servicios"}


def test_parse_coord_dms_and_decimal():
    assert ind.parse_coord("3°42'43.91\"O") == pytest.approx(-3.71220, abs=1e-4)
    assert ind.parse_coord("40°25'25.98\"N") == pytest.approx(40.42388, abs=1e-4)
    assert ind.parse_coord("-3,7038") == pytest.approx(-3.7038)
    assert ind.parse_coord(40.4) == 40.4


def test_gtfs_frequencies(tmp_path):
    """Metro y EMT publican viajes por frecuencia: 1 viaje plantilla cada 5 min de 6 a 10 h → 12 salidas/h."""
    z = tmp_path / "metro.zip"
    files = {
        "stops.txt": "stop_id,stop_lat,stop_lon\ns1,40.4,-3.7\ns2,40.41,-3.7\n",
        "routes.txt": "route_id,route_type\nL1,1\n",
        "trips.txt": "route_id,service_id,trip_id\nL1,LAB,tpl\n",
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                        "LAB,1,1,1,1,1,0,0,20261101,20261231\n",
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                          "tpl,00:00:00,00:00:00,s1,1\ntpl,00:02:00,00:02:00,s2,2\n",
        "frequencies.txt": "trip_id,start_time,end_time,headway_secs\ntpl,06:00:00,10:00:00,300\n",
    }
    with zipfile.ZipFile(z, "w") as zz:
        for name, txt in files.items():
            zz.writestr(name, txt)
    out = ind.departures_per_hour(z).set_index("stop_id")["salidas_hora"]
    assert out["s1"] == pytest.approx(12) and out["s2"] == pytest.approx(12)


def test_gtfs_informative_frequencies(tmp_path):
    """EMT: viajes reales con su hora y una fila de frecuencia informativa → no se expanden."""
    z = tmp_path / "emt.zip"
    trips = "".join(f"L1,LAB,t{i}\n" for i in range(4))
    st = "".join(f"t{i},07:{i * 15:02d}:00,07:{i * 15:02d}:00,s1,1\n" for i in range(4))
    freq = "".join(f"t{i},07:00:00,07:59:59,900\n" for i in range(4))
    files = {
        "stops.txt": "stop_id,stop_lat,stop_lon\ns1,40.4,-3.7\n",
        "routes.txt": "route_id,route_type\nL1,3\n",
        "trips.txt": "route_id,service_id,trip_id\n" + trips,
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                        "LAB,1,1,1,1,1,0,0,20261101,20261231\n",
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + st,
        "frequencies.txt": "trip_id,start_time,end_time,headway_secs\n" + freq,
    }
    with zipfile.ZipFile(z, "w") as zz:
        for name, txt in files.items():
            zz.writestr(name, txt)
    out = ind.departures_per_hour(z).set_index("stop_id")["salidas_hora"]
    # 4 salidas reales entre 7 y 9 h → 2 salidas/h (expandidas serían 4 × 4 / 2 = 8)
    assert out["s1"] == pytest.approx(2)


def test_service_day_ignores_overlap(tmp_path):
    """Horario viejo y nuevo solapados un martes: no se cuentan los dos a la vez."""
    z = tmp_path / "emt.zip"
    cal = ("service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
           "VIEJO,1,1,1,1,1,0,0,20261101,20261201\n"
           "NUEVO,1,1,1,1,1,0,0,20261201,20261231\n")
    with zipfile.ZipFile(z, "w") as zz:
        zz.writestr("calendar.txt", cal)
    day, active = ind._service_day(z)
    assert len(active) == 1
    assert day != "20261201"


def test_osm_filters():
    import osm
    expr, conds = osm.parse_filter('nwr["leisure"="garden"]["access"!="private"]')
    assert expr == "nwr/leisure=garden"
    assert osm.matches({"leisure": "garden"}, conds)
    assert not osm.matches({"leisure": "garden", "access": "private"}, conds)
    for filters in osm.CONFIG["categorias"].values():
        for f in filters:
            osm.parse_filter(f)


def test_tipos_y_parecidos():
    from clusters import tipos_y_parecidos
    rng = np.random.default_rng(1)
    # Dos grupos claros: centro (transporte alto, alquiler caro) y periferia (al revés)
    a = pd.DataFrame({f"{c}_norm": rng.normal(80 if c == "transporte" else 20, 3, 10) for c in CRITERIOS})
    b = pd.DataFrame({f"{c}_norm": rng.normal(20 if c == "transporte" else 80, 3, 10) for c in CRITERIOS})
    df = pd.concat([a, b], ignore_index=True)
    df.index = [f"{i:03d}" for i in range(20)]
    df["baja_densidad"] = False
    df.loc["019", "baja_densidad"] = True
    tipo, parecidos, meta = tipos_y_parecidos(df, k=2, n_parecidos=3)
    assert set(tipo.iloc[:10]) == {0} and set(tipo.iloc[10:]) == {1}  # tipo 0 = más transporte
    assert [m["n"] for m in meta] == [10, 9]  # la zona de baja densidad no cuenta para el ajuste
    for bid, ps in parecidos.items():
        ids = ps.split(",")
        assert len(ids) == 3 and bid not in ids and "019" not in ids
        assert all(tipo[i] == tipo[bid] for i in ids)


def test_sin_huecos_quita_rendijas_y_mantiene_enclaves():
    from shapely.geometry import Polygon
    rendija = [(10, 10), (11, 10), (11, 500), (10, 10)]            # ~245 m²
    grieta = [(50, 20), (54, 20), (54, 5000), (50, 20)]            # ~10.000 m², 4 m de ancho
    enclave = [(600, 600), (800, 600), (800, 800), (600, 800)]    # 40.000 m²
    p = Polygon([(0, 0), (1000, 0), (1000, 6000), (0, 6000)], [rendija, grieta, enclave])
    limpio = build.sin_huecos(p)
    assert len(limpio.interiors) == 1
    assert limpio.area == pytest.approx(1000 * 6000 - 200 * 200)


def test_linea_3_se_reconstruye(tmp_path):
    """El GTFS de Metro declara la línea 3 sin viajes: se añaden; si algún día los trae, no se tocan."""
    z = tmp_path / "metro.zip"
    def escribe(trips):
        with zipfile.ZipFile(z, "w") as zz:
            zz.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\n" + "".join(
                f"par_{i},{n},{40.3 + i / 100},-3.7\n" for i, n in enumerate(ind.LINEA_3)))
            zz.writestr("routes.txt", "route_id,route_type,route_short_name\n4__3___,1,3\nL1,1,1\n")
            zz.writestr("trips.txt", "route_id,service_id,trip_id\n" + trips)
            zz.writestr("calendar.txt", "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                                        "LAB,1,1,1,1,1,0,0,20261101,20261231\n")
            zz.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\na,07:10:00,07:10:00,par_5,1\n")
    escribe("L1,LAB,a\n")
    n = ind.salidas_por_linea(z).groupby("route_id")["salidas_hora"].agg(["size", "first"])
    assert n.loc["4__3___", "size"] == len(ind.LINEA_3) and n.loc["4__3___", "first"] == pytest.approx(30)  # 15/h por sentido
    escribe("4__3___,LAB,a\n")
    assert ind.departures_per_hour(z)["salidas_hora"].tolist() == [0.5]


def test_nombre_estacion():
    from transporte_detalle import _nombre_estacion as f
    assert [f(x) for x in ("ALFONSO XIII", "PRINCIPE DE VERGARA", "SAN FERMIN-ORCASUR", "ODONNELL", "Méndez Álvaro")] == \
        ["Alfonso XIII", "Príncipe de Vergara", "San Fermín-Orcasur", "O'Donnell", "Méndez Álvaro"]


def test_autovias_sin_mapa(tmp_path):
    assert ind.autovias_sin_mapa(tmp_path).empty  # sin el fichero, nada cambia
    (tmp_path / "ruido_incompleto.csv").write_text('barrio_id,nombre,vias\nm28047,Collado Villalba,"A-6, AP-6"\n')
    assert ind.autovias_sin_mapa(tmp_path)["m28047"] == "A-6, AP-6"


def test_datos_publicados_avisan_del_ruido_incompleto():
    """La web tiene que saber en qué municipios falta una autovía."""
    gj = json.loads((ROOT / "web" / "data" / "barrios.geojson").read_text())
    p = {f["properties"]["barrio_id"]: f["properties"] for f in gj["features"]}
    falta = ind.autovias_sin_mapa(ROOT / "data" / "external")
    assert len(falta) and set(falta.index) <= set(p)
    for bid, vias in falta.items():
        assert p[bid]["ruido_falta"] == vias
    assert sum(bool(q.get("ruido_falta")) for q in p.values()) == len(falta)
