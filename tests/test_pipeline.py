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
    assert score(df, {"alquiler": 3, "aire": 1}).tolist() == [75.0, 0.0]
    assert score(df, {}).tolist() == [50.0, 0.0]  # sin pesos = pesos iguales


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
    assert df.loc["011", "transporte_valor"] >= 20
    # Verde: 40.000 m² de parque en 011
    assert df.loc["011", "verde_valor"] > df.loc["022", "verde_valor"]
    # Alquiler sin datos: todo NaN, pero el resto sigue
    assert df["alquiler_valor"].isna().all()
    gj = json.loads((raw / "web" / "barrios.geojson").read_text())
    assert len(gj["features"]) == 4 and gj["features"][0]["properties"]["nombre"]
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


def test_poblacion_from_panel(raw):
    """El Panel usa '11.0' como código de barrio y el shapefile '011'."""
    (raw / "raw" / "poblacion").mkdir()
    rows = [("1", "Centro", f"{c}.0", n, "01/01/2025", "Número habitantes", v)
            for c, n, v in ((11, "Palacio", 23000), (12, "Embajadores", 46500),
                            (21, "Imperial", 24000), (22, "Acacias", 38000))]
    pd.DataFrame(rows, columns=["cod_distrito", "distrito", "cod_barrio", "barrio", "fecha_indicador",
                                "indicador_completo", "valor_indicador"]).to_csv(
        raw / "raw" / "poblacion" / "acumulado.csv", sep=";", index=False)
    pop = build.load_poblacion(build.load_barrios())
    assert pop.tolist() == [23000, 46500, 24000, 38000]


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
