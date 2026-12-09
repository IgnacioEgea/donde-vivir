"""Descarga las fuentes de Madrid definidas en sources.yaml.

Uso:
    python pipeline/download.py            # descarga todo
    python pipeline/download.py ruido gtfs_emt   # solo esas fuentes

Cada fuente se guarda en data/raw/<id>/ y el resultado de toda la ejecución
queda en data/raw/manifest.json (URL usada, tamaño, fecha, errores). Una fuente
que falla no detiene el resto: el informe final dice cuáles faltan.
"""

from __future__ import annotations

import json
import re
import ssl
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
SOURCES = Path(__file__).resolve().parent / "sources.yaml"
HEADERS = {"User-Agent": "donde-vivir-pipeline/0.1 (+https://github.com)"}
TIMEOUT = 120
# Una sesión para todo: algunos portales (MITECO) piden la cookie de su página
SESSION = requests.Session()


def load_sources() -> list[dict]:
    with open(SOURCES, encoding="utf-8") as f:
        return yaml.safe_load(f)["madrid"]


def resolve_ckan(src: dict) -> list[str]:
    """Pide a la API de CKAN las URL vigentes (si se configuró).

    Con `recurso` devuelve ese recurso; con `ultimos: N`, los N últimos CSV del
    paquete por nombre (en la Comunidad de Madrid, uno por año).
    """
    ckan = src.get("ckan")
    if not ckan:
        return []
    try:
        r = requests.get(ckan["api"], params={"id": ckan["paquete"]},
                         headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        resources = r.json()["result"]["resources"]
        if ckan.get("ultimos"):
            csvs = sorted((res for res in resources if str(res.get("format", "")).upper() == "CSV"),
                          key=lambda res: str(res.get("name", "")))
            return [res["url"] for res in csvs[-int(ckan["ultimos"]):]]
        for res in resources:
            if res.get("id") == ckan["recurso"] or ckan["recurso"] in res.get("url", ""):
                return [res["url"]]
    except Exception as exc:  # la API puede no estar disponible; usamos la URL fija
        print(f"  · CKAN no disponible ({exc}); uso la URL fija")
    return []


def discover_links(page_url: str) -> list[str]:
    """Lista los enlaces a ficheros de datos que aparecen en una página."""
    r = requests.get(page_url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    if "json" in r.headers.get("content-type", ""):
        text = json.dumps(r.json())
    else:
        text = r.text
    hrefs = re.findall(r'(?:href=|"href":\s*)"([^"]+)"', text)
    exts = (".xlsx", ".xls", ".csv", ".zip", ".json", ".geojson", ".gpkg")
    links = sorted({urljoin(page_url, h) for h in hrefs if h.lower().split("?")[0].endswith(exts)
                    or "collections/" in h})
    return links


def download(url: str, dest_dir: Path, retries: int = 4, referer: str | None = None) -> Path:
    """Descarga con reintentos: algunos portales cortan conexiones de vez en cuando."""
    verify: bool | str = True
    for attempt in range(1, retries + 1):
        try:
            return _download_once(url, dest_dir, verify, referer)
        except requests.exceptions.SSLError:
            if verify is not True:
                raise
            # Algunos servidores (p. ej. el INE) no envían el certificado intermedio.
            # Se descarga de la URL que indica el propio certificado y se verifica igual.
            verify = _bundle_con_intermedio(urlparse(url).hostname)
            print("  · el servidor no envía su certificado intermedio: lo descargo y verifico de nuevo")
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if attempt == retries or (status is not None and status < 500 and status != 429):
                raise
            print(f"  · intento {attempt} fallido ({type(exc).__name__}); reintento en {15 * attempt} s")
            time.sleep(15 * attempt)
    raise RuntimeError(f"No se pudo descargar {url}")


def _bundle_con_intermedio(host: str) -> str:
    """Raíces de certifi + el certificado intermedio que anuncia el servidor (AIA)."""
    import certifi

    leaf = ssl.get_server_certificate((host, 443))
    aia = subprocess.run(["openssl", "x509", "-noout", "-ext", "authorityInfoAccess"],
                         input=leaf, capture_output=True, text=True).stdout
    m = re.search(r"CA Issuers - URI:(\S+)", aia)
    if not m:
        raise RuntimeError(f"{host}: el certificado no indica dónde está su intermedio")
    der = requests.get(m.group(1), headers=HEADERS, timeout=TIMEOUT).content
    fmt = "PEM" if der.lstrip().startswith(b"-----") else "DER"
    pem = subprocess.run(["openssl", "x509", "-inform", fmt, "-outform", "PEM"],
                         input=der, capture_output=True, check=True).stdout
    bundle = RAW / f".ca-{host}.pem"
    bundle.parent.mkdir(parents=True, exist_ok=True)
    bundle.write_bytes(Path(certifi.where()).read_bytes() + b"\n" + pem)
    return str(bundle)


def _download_once(url: str, dest_dir: Path, verify: bool | str = True, referer: str | None = None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    headers = {**HEADERS, **({"Referer": referer} if referer else {})}
    with SESSION.get(url, headers=headers, timeout=TIMEOUT, stream=True, verify=verify) as r:
        r.raise_for_status()
        name = filename_from(r, url)
        path = dest_dir / name
        parcial = path.with_name(path.name + ".part")  # no pisa la copia anterior si se corta
        with open(parcial, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
        parcial.replace(path)
    if zipfile.is_zipfile(path) and not path.suffix == ".zip":
        path = path.rename(path.with_suffix(".zip"))
    return path


def descargar_ogcapi(cfg: dict, dest_dir: Path) -> dict:
    """Descarga de un servicio OGC API - Features las colecciones cuyo id o título
    contiene todas las palabras de cfg['buscar'], recortadas a cfg['bbox'] (lon/lat).

    Guarda una FeatureCollection GeoJSON por colección en dest_dir.
    """
    base = cfg["url"].rstrip("/")
    cols = SESSION.get(f"{base}/collections", params={"f": "json"}, headers=HEADERS, timeout=TIMEOUT)
    cols.raise_for_status()
    todas = cols.json().get("collections", [])
    palabras = [w.lower() for w in cfg["buscar"]]
    elegidas = [c for c in todas
                if all(w in f"{c.get('id', '')} {c.get('title', '')}".lower() for w in palabras)]
    print(f"  · {len(todas)} colecciones; elegidas: {[c['id'] for c in elegidas]}")
    if not elegidas:
        print("  · colecciones disponibles: " + ", ".join(f"{c.get('id')} ({c.get('title')})" for c in todas)[:3000])
        raise RuntimeError(f"ninguna colección contiene {palabras}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    ficheros = []
    for c in elegidas:
        url = f"{base}/collections/{c['id']}/items"
        params = {"f": "json", "bbox": ",".join(map(str, cfg["bbox"])), "limit": cfg.get("limite", 1000)}
        feats = []
        while url:
            r = SESSION.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
            r.raise_for_status()
            data = r.json()
            feats += data.get("features", [])
            url = next((l["href"] for l in data.get("links", []) if l.get("rel") == "next"), None)
            params = None  # el enlace «next» ya lleva los parámetros
        out = dest_dir / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', c['id'])}.geojson"
        out.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False))
        print(f"  ✓ {c['id']}: {len(feats)} elementos ({out.stat().st_size / 1e6:.1f} MB)")
        ficheros.append(out.name)
    return {"url": base, "contenido": ficheros}


def filename_from(resp: requests.Response, url: str) -> str:
    cd = resp.headers.get("content-disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
    if m:
        return m.group(1)
    tail = url.rstrip("/").split("/")[-1].split("?")[0]
    return tail if "." in tail else f"{tail or 'descarga'}.bin"


def unzip(path: Path) -> list[str]:
    if path.suffix != ".zip" or not zipfile.is_zipfile(path):
        return []
    with zipfile.ZipFile(path) as z:
        z.extractall(path.parent)
        return z.namelist()


def main(only: list[str]) -> int:
    sources = [s for s in load_sources() if not only or s["id"] in only]
    manifest = {"ejecutado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "fuentes": {}}
    failed_required = []

    for src in sources:
        sid = src["id"]
        print(f"→ {sid}: {src['titulo']}")
        entry = {"titulo": src["titulo"], "licencia": src.get("licencia"),
                 "ficha": src.get("ficha")}
        try:
            if src.get("descubrir"):
                entry["enlaces_descubiertos"] = discover_links(src["descubrir"])
                print(f"  · {len(entry['enlaces_descubiertos'])} enlaces encontrados")
            if src.get("ogcapi"):
                entry.update(estado="ok", **descargar_ogcapi(src["ogcapi"], RAW / sid))
                manifest["fuentes"][sid] = entry
                continue
            urls = resolve_ckan(src) or ([src["url"]] if src.get("url") else [])
            url = urls[0] if urls else None
            if not url and src.get("manual") and (ROOT / src["manual"]).exists():
                entry.update(estado="ok", fichero=src["manual"], nota="fichero preparado a mano")
                print(f"  ✓ {src['manual']} (preparado a mano)")
            elif not url:
                entry["estado"] = "sin_url"
                print("  · sin URL fija todavía (revisar enlaces descubiertos)")
            else:
                referer = None
                for url in urls:
                    try:
                        path = download(url, RAW / sid, referer=referer)
                    except Exception as exc:
                        alternativas = src.get("alternativas") if len(urls) == 1 else None
                        if not alternativas:
                            raise
                        print(f"  ✗ {type(exc).__name__}: pruebo las alternativas")
                        for alt in alternativas:
                            try:
                                path, url = download(alt, RAW / sid, retries=2), alt
                                break
                            except Exception as exc2:
                                print(f"  ✗ {alt}: {type(exc2).__name__}")
                        else:
                            raise
                    if "zip" in str(src.get("formato", "")) and not zipfile.is_zipfile(path):
                        html = path.read_bytes()[:20000].decode("utf-8", "replace")
                        titulo = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
                        texto = re.sub(r"<[^>]+>|\s+", " ", re.sub(r"(?is)<(script|style).*?</\1>", "", html))
                        muestra = f"título «{titulo.group(1).strip() if titulo else '-'}» · {texto.strip()[:300]}"
                        path.unlink()
                        raise RuntimeError(f"se esperaba un ZIP y llegó otra cosa ({path.name}): {muestra}")
                    entry.update(estado="ok", url=url, fichero=str(path.relative_to(ROOT)),
                                 bytes=path.stat().st_size, contenido=unzip(path)[:50])
                    print(f"  ✓ {path.name} ({path.stat().st_size / 1e6:.1f} MB)")
        except Exception as exc:
            anteriores = sorted(p for p in (RAW / sid).glob("*") if p.is_file() and p.suffix != ".part") if (RAW / sid).is_dir() else []
            if anteriores:  # copia de una ejecución anterior (caché de Actions)
                entry.update(estado="ok", fichero=str(anteriores[0].relative_to(ROOT)),
                             nota=f"copia anterior: la descarga falló ({str(exc)[:200]})")
                print(f"  ✗ {exc}\n  ✓ uso la copia anterior {anteriores[0].name}")
            else:
                entry.update(estado="error", error=str(exc)[:500])
                print(f"  ✗ {exc}")
        if entry.get("estado") != "ok" and not src.get("opcional"):
            failed_required.append(sid)
        manifest["fuentes"][sid] = entry

    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / "manifest.json"
    previous = json.loads(out.read_text()) if out.exists() and only else {"fuentes": {}}
    previous["fuentes"].update(manifest["fuentes"])
    previous["ejecutado"] = manifest["ejecutado"]
    out.write_text(json.dumps(previous, ensure_ascii=False, indent=2))

    print("\nResumen:")
    for sid, e in manifest["fuentes"].items():
        print(f"  {e['estado']:8} {sid}")
    if failed_required:
        print(f"\nFaltan fuentes obligatorias: {', '.join(failed_required)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
