import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from build_codigos_postales import clave, normaliza_cp, relaciona  # noqa: E402


def tabla(filas):
    return pd.DataFrame(filas, columns=["cp", "barrio_id", "n"])


def test_normaliza_cp():
    out = normaliza_cp(pd.Series(["28013", " 28013 ", "28013.0", "45001", "2801", None]))
    assert out.tolist()[:3] == ["28013"] * 3
    assert out[3:].isna().all()


def test_ordena_por_direcciones_y_quita_restos():
    capital = tabla([("28013", "011", 300), ("28013", "015", 500), ("28013", "016", 2)])
    out = relaciona(capital, tabla([]), set(), {"011", "015", "016"})
    assert out == {"28013": ["015", "011"]}


def test_osm_mal_escrito_se_descarta_y_geonames_completa():
    ids = {"m28006", "m28070"}
    # 28999 aparece una vez en Alcobendas: errata. 28108 lo confirma GeoNames
    osm = tabla([("28108", "m28006", 40), ("28999", "m28006", 1), ("28100", "m28006", 60)])
    geonames = {("28108", "28006"), ("28191", "28070"), ("28001", "28079")}
    out = relaciona(tabla([]), osm, geonames, ids)
    assert out == {"28100": ["m28006"], "28108": ["m28006"], "28191": ["m28070"]}


def test_nombres_de_municipio():
    assert clave("La Hiruela") == clave("Hiruela, La")
    assert clave("Prádena del Rincón") == clave("Pradena del Rincon")
