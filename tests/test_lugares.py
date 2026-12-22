import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from build_lugares import asigna, clave, nombre_valido  # noqa: E402


def test_clave_ignora_prefijos_tildes_y_espacios():
    assert clave("Urbanización Parque Lagos") == clave("Parquelagos") == "parquelagos"
    assert clave("Colonia") == "colonia"  # si solo queda el prefijo, no se vacía


def test_nombre_valido():
    assert nombre_valido("La Navata")
    assert not nombre_valido("R-3") and not nombre_valido("12") and not nombre_valido("Parcela 6")


def test_asigna_quita_repetidos_y_el_nombre_de_la_zona():
    zonas = gpd.GeoDataFrame({"barrio_id": ["m1", "m2", "101"], "nombre": ["Galapagar", "Torrelodones", "Los Cármenes"],
                              "distrito": ["", "", "Latina"], "tipo_zona": ["municipio", "municipio", "barrio"]},
                             geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(2, 0, 3, 1)], crs=4326)
    lugares = pd.DataFrame([
        ("Urbanización Parquelagos", 6, 0.6, 0.6), ("Parquelagos", 2, 0.5, 0.5),
        ("Galapagar", 0, 0.2, 0.2), ("Los Peñascales", 2, 1.5, 0.5), ("Lejos", 2, 9.0, 9.0), ("Latina", 2, 2.5, 0.5),
    ], columns=["nombre", "orden", "lon", "lat"])
    assert asigna(lugares, zonas) == [["Los Peñascales", "m2", 1.5, 0.5], ["Parquelagos", "m1", 0.5, 0.5]]
