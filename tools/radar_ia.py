#!/usr/bin/env python3
"""IA del radar: compara la lluvia que estima el radar (RainViewer, colores «Universal Blue» → dBZ →
Marshall-Palmer) encima de cada pluviómetro de alrededor con lo que de verdad recogen (Meteocat, cada 30 min).
Aprende un factor de corrección (y cuánto acierta si llueve o no) → radar_ia.json, que usa la app para
«lluvia en ~X min» y la intensidad.

Guarda en datos/: radar_estaciones.json (radar encima de cada estación, cada 10 min) y lluvia_estaciones.json.
"""
import io, json, math, os, subprocess, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

try:
    from PIL import Image
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--user", "pillow"], check=False)
    try:
        import site; sys.path.append(site.getusersitepackages())
        from PIL import Image
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "pillow"], check=False)
        from PIL import Image

UA = {"User-Agent": "Mozilla/5.0 (estacion-meteorologica, uso personal)"}
RE = os.path.join("datos", "radar_estaciones.json")
LL = os.path.join("datos", "lluvia_estaciones.json")
OUT = "radar_ia.json"
Z = 7
UB = [[136,221,238,15],[108,209,235,16],[81,197,232,17],[54,186,229,18],[27,174,226,19],[0,163,224,20],[0,154,213,21],[0,145,202,22],[0,136,191,23],[0,127,180,24],[0,119,170,25],[0,112,163,26],[0,105,156,27],[0,98,149,28],[0,91,142,29],[0,85,136,30],[0,81,128,31],[0,78,120,32],[0,74,112,33],[0,71,104,34],[255,238,0,35],[255,224,0,36],[255,210,0,37],[255,197,0,38],[255,183,0,39],[255,170,0,40],[255,159,0,41],[255,149,0,42],[255,139,0,43],[255,129,0,44],[255,68,0,45],[242,54,0,46],[230,40,0,47],[217,27,0,48],[205,13,0,49],[193,0,0,50],[168,0,0,51],[143,0,0,52],[118,0,0,53],[93,0,0,54],[255,170,255,55],[255,159,255,56],[255,149,255,57],[255,139,255,58],[255,129,255,59],[255,119,255,60],[255,108,255,61],[255,98,255,62],[255,88,255,63],[255,78,255,64],[255,255,255,65]]


def leer(url, t=40):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=t) as r:
        return r.read()


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, o):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, separators=(",", ":"))


def dbz(px):
    r, g, b, a = px
    if a < 200:
        return 0
    best, bd = 0, 1e9
    for c in UB:
        d = (r - c[0]) ** 2 + (g - c[1]) ** 2 + (b - c[2]) ** 2
        if d < bd:
            bd, best = d, c[3]
    return best if bd < 6000 else 0


def mmh(z):
    return (10 ** (z / 10) / 200) ** (1 / 1.6) if z else 0.0


def pos(lat, lon):
    n = 2 ** Z
    fx = (lon + 180) / 360 * n
    fy = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return int(fx), int(fy), int((fx - int(fx)) * 256), int((fy - int(fy)) * 256)


ahora = datetime.now(timezone.utc)
est = [s for s in (cargar("meteocat_estado.json", {}).get("cerca") or []) if s.get("km", 99) <= 30][:10]
if not est:
    print("Radar IA: sin lista de estaciones")
    raise SystemExit(0)
R = cargar(RE, {})

# 1) radar encima de cada estación en los fotogramas nuevos
try:
    wm = json.loads(leer("https://api.rainviewer.com/public/weather-maps.json"))
    host = wm.get("host") or "https://tilecache.rainviewer.com"
    nuevos = 0
    for f in (wm.get("radar") or {}).get("past") or []:
        t = datetime.fromtimestamp(f["time"], timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        if t in R:
            continue
        tiles, fila = {}, {}
        for s in est:
            tx, ty, px, py = pos(s["lat"], s["lon"])
            if (tx, ty) not in tiles:
                url = host + f["path"] + "/256/%d/%d/%d/2/1_0.png" % (Z, tx, ty)
                tiles[(tx, ty)] = Image.open(io.BytesIO(leer(url))).convert("RGBA")
            im = tiles[(tx, ty)]
            vals = [mmh(dbz(im.getpixel((min(255, max(0, px + dx)), min(255, max(0, py + dy)))))) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
            fila[s["codi"]] = round(sum(vals) / len(vals), 2)
        R[t] = fila
        nuevos += 1
    lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H:%MZ")
    R = {k: v for k, v in sorted(R.items()) if k >= lim}
    guardar(RE, R)
    print("Radar IA: %d fotogramas nuevos · %d guardados" % (nuevos, len(R)))
except Exception as e:
    print("Radar IA: fallo al leer el radar:", e)

# 2) lluvia de los pluviómetros cada 30 min (datos abiertos de Meteocat)
L = cargar(LL, {})
try:
    codis = ",".join("'%s'" % s["codi"] for s in est)
    q = urllib.parse.urlencode({"$select": "codi_estacio, data_lectura, valor_lectura",
                                "$where": "codi_estacio in(%s) AND codi_variable='35' AND data_lectura >= '%s'" % (codis, (ahora - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%S")),
                                "$limit": 5000})
    for r in json.loads(leer("https://analisi.transparenciacatalunya.cat/resource/nzvn-apee.json?" + q, 60)):
        L.setdefault(r["data_lectura"][:16] + "Z", {})[r["codi_estacio"]] = float(r["valor_lectura"])
    lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H:%MZ")
    L = {k: v for k, v in sorted(L.items()) if k >= lim}
    guardar(LL, L)
except Exception as e:
    print("Radar IA: fallo de los pluviómetros:", e)

# 3) aprender: mm del radar en cada media hora frente a mm del pluviómetro
pares = []
for t, fila in L.items():
    t0 = datetime.fromisoformat(t.replace("Z", "+00:00"))
    fr = [R[k] for k in R if t0 <= datetime.fromisoformat(k.replace("Z", "+00:00")) < t0 + timedelta(minutes=30)]
    if len(fr) < 2:
        continue
    for c, mm in fila.items():
        rs = [x[c] for x in fr if c in x]
        if len(rs) < 2:
            continue
        rad = sum(rs) / len(rs) * 0.5  # mm/h medio × 0,5 h
        if rad > 0.05 or mm > 0.1:
            pares.append((t, c, rad, mm))
mojados = [p for p in pares if p[3] >= 0.2 and p[2] > 0.05]
res = {"pairs": len(pares), "wet": len(mojados), "need": 40, "updated": ahora.isoformat(timespec="seconds")}
if pares:
    si = sum(1 for p in pares if p[2] > 0.05 and p[3] >= 0.2)
    falsas = sum(1 for p in pares if p[2] > 0.05 and p[3] < 0.2)
    fallos = sum(1 for p in pares if p[2] <= 0.05 and p[3] >= 0.2)
    res["pod"] = round(si / max(1, si + fallos), 2)   # de las veces que llovió, cuántas lo vio el radar
    res["far"] = round(falsas / max(1, si + falsas), 2)  # de las veces que el radar vio lluvia, cuántas no cayó nada
if len(mojados) >= 40:
    # factor en escala logarítmica (robusto): mediana de pluviómetro / radar
    mojados.sort(key=lambda p: p[0])
    npr = max(10, len(mojados) // 4)
    ent, pru = mojados[:-npr], mojados[-npr:]
    ratios = sorted(math.log(p[3] / p[2]) for p in ent)
    k = math.exp(ratios[len(ratios) // 2])
    k = max(0.3, min(4.0, k))
    e_raw = sum(abs(p[2] - p[3]) for p in pru) / len(pru)
    e_ia = sum(abs(p[2] * k - p[3]) for p in pru) / len(pru)
    res.update({"factor": round(k, 2), "mae_raw": round(e_raw, 2), "mae_ia": round(e_ia, 2), "use": e_ia < e_raw})
print("Radar IA:", res)
guardar(OUT, res)
