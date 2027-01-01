#!/usr/bin/env python3
"""IA que decide cuánto fiarse del radar previsto y cuánto del modelo → radar_mezcla.json

El mapa enseña el «radar previsto» (la lluvia del radar movida según su desplazamiento) y después el modelo.
Esta IA lo comprueba de verdad en las ~41 estaciones de la provincia:
1) cada vuelta mide el radar encima de cada estación (cada fotograma nuevo) y calcula hacia dónde se mueve
   la lluvia (comparando los dos últimos fotogramas);
2) guarda lo que el radar previsto dice que lloverá dentro de 30, 60, 90, 120 y 180 min, y lo que da el modelo;
3) cuando llega esa hora, lo compara con lo que vio el radar (corregido con los pluviómetros).
Con eso aprende, para cada plazo, el peso del radar frente al modelo (y si llueve o no, quién acierta más).
Cuando tiene suficientes casos con lluvia y la mezcla acierta más que cada uno solo, marca «lista» y la app
alarga o acorta el radar previsto según lo aprendido; hasta entonces la app sigue como siempre.
"""
import io, json, math, os, subprocess, sys, time, urllib.parse, urllib.request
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

# colores del radar → dBZ (los mismos que la IA del radar; se leen de su fichero sin ejecutarlo)
_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "radar_ia.py"), encoding="utf-8").read()
UB = eval(next(l for l in _src.splitlines() if l.startswith("UB = "))[5:])


def mmh(z):
    return (10 ** (z / 10) / 200) ** (1 / 1.6) if z else 0.0

UA = {"User-Agent": "Mozilla/5.0 (estacion-meteorologica, uso personal)"}
D = os.path.join("datos", "radar_mezcla")
OUT = "radar_mezcla.json"
Z = 7
TX, TY = (64, 66), (46, 49)     # teselas de zoom 7 que cubren Cataluña (x 64–65, y 46–48)
PLAZOS = [30, 60, 90, 120, 180]
PASO = 4                        # píxeles por celda para calcular el desplazamiento
ahora = datetime.now(timezone.utc)
T0 = time.time()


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
    json.dump(o, open(p, "w", encoding="utf-8"), separators=(",", ":"))


_C = {}


def dbz(px):
    r, g, b, a = px
    if a < 200:
        return 0
    k = (r, g, b)
    if k in _C:
        return _C[k]
    best, bd = 0, 1e9
    for c in UB:
        d = (r - c[0]) ** 2 + (g - c[1]) ** 2 + (b - c[2]) ** 2
        if d < bd:
            bd, best = d, c[3]
    _C[k] = best if bd < 6000 else 0
    return _C[k]


def pix(lat, lon):
    """posición en píxeles dentro del mosaico de teselas (origen: esquina de la tesela TX[0], TY[0])"""
    n = 2 ** Z
    fx = (lon + 180) / 360 * n
    fy = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return (fx - TX[0]) * 256, (fy - TY[0]) * 256


def mosaico(host, path):
    W, H = (TX[1] - TX[0]) * 256, (TY[1] - TY[0]) * 256
    im = Image.new("RGBA", (W, H))
    for x in range(TX[0], TX[1]):
        for y in range(TY[0], TY[1]):
            t = Image.open(io.BytesIO(leer(host + path + "/256/%d/%d/%d/2/1_0.png" % (Z, x, y)))).convert("RGBA")
            im.paste(t, ((x - TX[0]) * 256, (y - TY[0]) * 256))
    return im


def valor(im, x, y):
    W, H = im.size
    vals = []
    for dx in (-2, 0, 2):
        for dy in (-2, 0, 2):
            xx, yy = int(round(x + dx)), int(round(y + dy))
            if 0 <= xx < W and 0 <= yy < H:
                vals.append(mmh(dbz(im.getpixel((xx, yy)))))
    return round(sum(vals) / len(vals), 2) if vals else None


def rejilla(im):
    W, H = im.size
    return [[1 if dbz(im.getpixel((x, y))) >= 20 else 0 for x in range(0, W, PASO)] for y in range(0, H, PASO)]


def movimiento(g0, g1, minutos):
    """desplazamiento (píxeles por minuto) que mejor lleva la lluvia del fotograma anterior al último"""
    ny, nx = len(g0), len(g0[0])
    if sum(map(sum, g0)) < 30 or sum(map(sum, g1)) < 30:
        return None
    mejor, bx, by = -1, 0, 0
    R = 6
    for sy in range(-R, R + 1):
        for sx in range(-R, R + 1):
            sc = 0
            for y in range(max(0, -sy), min(ny, ny - sy)):
                f0, f1 = g0[y], g1[y + sy]
                for x in range(max(0, -sx), min(nx, nx - sx)):
                    if f0[x] and f1[x + sx]:
                        sc += 1
            if sc > mejor or (sc == mejor and sx * sx + sy * sy < bx * bx + by * by):
                mejor, bx, by = sc, sx, sy
    return bx * PASO / minutos, by * PASO / minutos


ests = cargar(os.path.join("datos", "region", "estaciones.json"), [])
if not ests:
    print("Radar y modelo: faltan estaciones"); sys.exit(0)
OBS = cargar(os.path.join(D, "obs.json"), {})       # {hora 'YYYY-MM-DDTHH:MMZ': {estación: mm/h del radar}}
PRV = cargar(os.path.join(D, "prev.json"), {})      # {emisión: {"mv": [vx, vy], plazo: {estación: [radar previsto, modelo]}}}
MOD = cargar(os.path.join(D, "modelo.json"), {})    # {"hora": emisión del modelo, "h": {hora UTC: {estación: mm/h}}}
RIA = cargar("radar_ia.json", {})
k_ria = RIA.get("factor", 1.0) if RIA.get("use") else 1.0

# 1) fotogramas nuevos del radar: lluvia encima de cada estación
try:
    wm = json.loads(leer("https://api.rainviewer.com/public/weather-maps.json"))
    host = wm.get("host") or "https://tilecache.rainviewer.com"
    past = (wm.get("radar") or {}).get("past") or []
    ims = {}
    for f in past[-6:]:
        t = datetime.fromtimestamp(f["time"], timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        if t in OBS and f is not past[-1] and f is not past[-2]:
            continue
        ims[t] = mosaico(host, f["path"])
        fila = {}
        for e in ests:
            x, y = pix(e["lat"], e["lon"])
            v = valor(ims[t], x, y)
            if v is not None:
                fila[e["id"]] = v
        OBS[t] = fila
    claves = sorted(ims)
    print("Radar y modelo: %d fotogramas leídos" % len(claves))
except Exception as e:
    print("Radar y modelo: fallo al leer el radar", e); claves, ims = [], {}

# 2) modelo: lluvia por horas en las estaciones (se pide una vez por hora)
hora = ahora.strftime("%Y-%m-%dT%H")
if MOD.get("hora") != hora:
    try:
        q = {"latitude": ",".join(str(e["lat"]) for e in ests), "longitude": ",".join(str(e["lon"]) for e in ests),
             "hourly": "precipitation", "forecast_hours": 6, "timezone": "GMT"}
        r = json.loads(leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q), 60))
        h = {}
        for e, loc in zip(ests, r if isinstance(r, list) else [r]):
            for t, v in zip(loc["hourly"]["time"], loc["hourly"]["precipitation"]):
                if v is not None:
                    h.setdefault(t[:13], {})[e["id"]] = v   # mm en la hora que termina a esa hora
        MOD = {"hora": hora, "h": h}
    except Exception as e:
        print("Radar y modelo: fallo del modelo", e)


def modelo_en(t_valida, sid):
    """mm/h del modelo en la hora que contiene t_valida"""
    k = (t_valida + timedelta(minutes=59)).strftime("%Y-%m-%dT%H")
    return (MOD.get("h") or {}).get(k, {}).get(sid)


# 3) radar previsto desde el último fotograma
if len(claves) >= 2:
    t1, t0_ = claves[-1], claves[-2]
    dt_min = (datetime.fromisoformat(t1.replace("Z", "+00:00")) - datetime.fromisoformat(t0_.replace("Z", "+00:00"))).total_seconds() / 60
    mv = movimiento(rejilla(ims[t0_]), rejilla(ims[t1]), max(5, dt_min))
    if t1 not in PRV:
        em = {"mv": mv}
        te = datetime.fromisoformat(t1.replace("Z", "+00:00"))
        for L in PLAZOS:
            fila = {}
            for e in ests:
                x, y = pix(e["lat"], e["lon"])
                nc = valor(ims[t1], x - mv[0] * L, y - mv[1] * L) if mv else None   # la lluvia que llegará ahí
                md = modelo_en(te + timedelta(minutes=L), e["id"])
                if nc is not None or md is not None:
                    fila[e["id"]] = [None if nc is None else round(nc * k_ria, 2), md]
            em[str(L)] = fila
        PRV[t1] = em
    print("Radar y modelo: desplazamiento", None if not mv else "%.2f, %.2f px/min" % mv)

# 4) comprobar las previsiones que ya han llegado a su hora
lim = (ahora - timedelta(days=2)).strftime("%Y-%m-%dT%H:%MZ")   # lo observado solo hace falta hasta comprobar las previsiones
OBS = {k: v for k, v in sorted(OBS.items()) if k >= lim}
PRV = {k: v for k, v in sorted(PRV.items()) if k >= lim}
obs_t = sorted(OBS)


def observado(tv, sid):
    best, bd = None, 1e9
    for k in obs_t:
        d = abs((datetime.fromisoformat(k.replace("Z", "+00:00")) - tv).total_seconds())
        if d < bd:
            bd, best = d, k
    if best is None or bd > 360:
        return None
    v = OBS[best].get(sid)
    return None if v is None else v * k_ria


# (búsqueda rápida: índice de horas observadas)
idx_obs = {k: datetime.fromisoformat(k.replace("Z", "+00:00")) for k in obs_t}
CASOS = cargar(os.path.join(D, "casos.json"), {})   # {plazo: [[emisión, radar previsto, modelo, observado], ...]} (solo con lluvia)
for te in list(PRV):
    em = PRV[te]; t_e = datetime.fromisoformat(te.replace("Z", "+00:00"))
    for L in PLAZOS:
        if str(L) not in em:
            continue
        tv = t_e + timedelta(minutes=L)
        if tv > ahora - timedelta(minutes=5):
            continue
        k_obs = min(idx_obs, key=lambda k: abs((idx_obs[k] - tv).total_seconds())) if idx_obs else None
        if k_obs and abs((idx_obs[k_obs] - tv).total_seconds()) <= 360:
            for sid, (nc, md) in em[str(L)].items():
                o = OBS[k_obs].get(sid)
                if o is None or nc is None or md is None:
                    continue
                o = round(o * k_ria, 2)
                if o > 0.1 or nc > 0.1 or md > 0.1:
                    CASOS.setdefault(str(L), []).append([te, nc, md, o])
        del em[str(L)]   # comprobado (o sin radar a esa hora): ya no hace falta guardarlo
    if not any(str(L) in em for L in PLAZOS):
        del PRV[te]
lim2 = (ahora - timedelta(days=730)).strftime("%Y-%m-%dT%H:%MZ")
CASOS = {L: [c for c in v if c[0] >= lim2] for L, v in CASOS.items()}
res = {"updated": ahora.isoformat(timespec="seconds"), "leads": PLAZOS, "w": {}, "stats": {}, "ready": False}
for L in PLAZOS:
    casos = [(c[1], c[2], c[3]) for c in CASOS.get(str(L), [])]
    n = len(casos); mojados = sum(1 for c in casos if c[2] >= 0.5)
    st = {"cases": n, "wet": mojados}
    if n >= 30:
        # peso del radar que minimiza el error cuadrático de la mezcla (entre 0 y 1)
        num = sum((c[0] - c[1]) * (c[2] - c[1]) for c in casos); den = sum((c[0] - c[1]) ** 2 for c in casos) or 1e-9
        w = max(0.0, min(1.0, num / den))
        e_nc = sum(abs(c[0] - c[2]) for c in casos) / n
        e_md = sum(abs(c[1] - c[2]) for c in casos) / n
        e_mx = sum(abs(w * c[0] + (1 - w) * c[1] - c[2]) for c in casos) / n
        # ¿llueve o no? (≥0,5 mm/h): índice de acierto (CSI) de cada uno
        def csi(i):
            a = sum(1 for c in casos if c[i] >= 0.5 and c[2] >= 0.5); fa = sum(1 for c in casos if c[i] >= 0.5 and c[2] < 0.5)
            fm = sum(1 for c in casos if c[i] < 0.5 and c[2] >= 0.5)
            return round(a / max(1, a + fa + fm), 2)
        st.update({"w_radar": round(w, 2), "mae_radar": round(e_nc, 2), "mae_model": round(e_md, 2), "mae_mix": round(e_mx, 2),
                   "csi_radar": csi(0), "csi_model": csi(1)})
        res["w"][str(L)] = round(w, 2)
    res["stats"][str(L)] = st
# lista cuando hay suficientes casos con lluvia en los plazos cortos y la mezcla mejora a los dos
s60 = res["stats"].get("60", {})
res["ready"] = bool(s60.get("wet", 0) >= 200 and s60.get("mae_mix", 9) < min(s60.get("mae_radar", 0), s60.get("mae_model", 0)))
guardar(os.path.join(D, "obs.json"), OBS); guardar(os.path.join(D, "prev.json"), PRV); guardar(os.path.join(D, "modelo.json"), MOD)
guardar(os.path.join(D, "casos.json"), CASOS)
guardar(OUT, res)
print("Radar y modelo:", {L: res["stats"][str(L)] for L in ("30", "60", "120")}, "· lista" if res["ready"] else "· aprendiendo")
print("Radar y modelo listo en %d s" % (time.time() - T0))
