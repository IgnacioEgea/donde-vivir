# Genera el HTML de la imagen de vista previa (1200x630) con los barrios reales.
# Uso: python scripts/make_og_html.py web/data/barrios.geojson > og.html y captura a 1200x630 → web/og.png
import json, math, sys
d = json.load(open(sys.argv[1]))
# Equilibrado: media simple de los _norm
C = ["alquiler", "aire", "transporte", "ruido", "verde", "servicios"]
sc = {}
for f in d["features"]:
    p = f["properties"]; v = [p[f"{c}_norm"] for c in C if p.get(f"{c}_norm") is not None]
    sc[p["barrio_id"]] = sum(v) / len(v)
vals = sorted(v for k, v in sc.items())
br = [vals[int(q * (len(vals) - 1))] for q in (0.2, 0.4, 0.6, 0.8)]
ramp = ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
lat0 = 40.5; kx = math.cos(math.radians(lat0))
pts = [(x * kx, -y) for f in d["features"] for poly in ([f["geometry"]["coordinates"]] if f["geometry"]["type"] == "Polygon" else f["geometry"]["coordinates"]) for x, y in poly[0]]
minx = min(p[0] for p in pts); maxx = max(p[0] for p in pts); miny = min(p[1] for p in pts); maxy = max(p[1] for p in pts)
W, H = 560, 590; s = min(W / (maxx - minx), H / (maxy - miny))
def path(g):
    polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return "".join("M" + "L".join(f"{(x*kx-minx)*s:.1f},{(-y-miny)*s:.1f}" for x, y in poly[0]) + "Z" for poly in polys)
out = []
for f in d["features"]:
    p = f["properties"]
    if p["baja_densidad"]:
        fill = "url(#hatch)"
    else:
        fill = ramp[sum(sc[p["barrio_id"]] >= b for b in br)]
    out.append(f'<path d="{path(f["geometry"])}" fill="{fill}" stroke="#fff" stroke-width="0.4"/>')
svg = f'''<svg width="{(maxx-minx)*s:.0f}" height="{(maxy-miny)*s:.0f}" xmlns="http://www.w3.org/2000/svg">
<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
<rect width="6" height="6" fill="#f1f0eb"/><line x1="0" y1="0" x2="0" y2="6" stroke="#8a8c93" stroke-width="1.2"/></pattern></defs>{"".join(out)}</svg>'''
print(f'''<!doctype html><html><head><meta charset="utf-8"><style>
body{{margin:0;width:1200px;height:630px;background:#f6f5f1;font-family:Inter,system-ui,sans-serif;color:#17181b;display:flex;overflow:hidden}}
.t{{flex:1;padding:72px 0 64px 72px;display:flex;flex-direction:column}}
.logo{{width:64px;height:64px}}
h1{{font-size:56px;letter-spacing:-0.03em;margin:36px 0 0;line-height:1.02}}
h1 span{{color:#8a8c93;font-weight:500}}
p{{font-size:27px;line-height:1.35;color:#5d5f66;margin:22px 40px 0 0}}
.chips{{margin-top:auto;display:flex;flex-wrap:wrap;gap:10px;max-width:520px}}
.chips span{{border:1.5px solid #e4e2dc;background:#fff;border-radius:99px;padding:8px 16px;font-size:19px;color:#5d5f66}}
.m{{width:600px;display:flex;align-items:center;justify-content:center;padding-right:24px}}
</style></head><body><div class="t">
<svg class="logo" viewBox="0 0 32 32"><rect width="32" height="32" rx="9" fill="#1b64be"/><path d="M8 22.5 13 9l5 9 3-5 3 9.5" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
<h1>¿Dónde vivir?<br><span style="font-size:44px">Comunidad de Madrid</span></h1>
<p>131 barrios de la capital y 178 municipios, puntuados según lo que te importa con datos abiertos.</p>
<div class="chips"><span>Alquiler</span><span>Aire</span><span>Transporte</span><span>Ruido</span><span>Zonas verdes</span><span>Servicios</span></div>
</div><div class="m">{svg}</div></body></html>''')
