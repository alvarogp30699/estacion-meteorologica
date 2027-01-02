#!/usr/bin/env python3
"""IA de la calidad del aire en toda Cataluña → aire_region.json

En casa ya hay una IA del aire (Vila-seca, tools/aire.py). Esta hace lo mismo con todas las estaciones
automáticas de la XVPCA (Generalitat): aprende cómo falla el modelo europeo CAMS en cada contaminante
(ozono, NO2, PM10, PM2,5) comparándolo con lo medido, con una sola IA para todas (con la posición de cada
estación). Fuera de casa, la app usa la estación más cercana (≤ 25 km).
- Medido: un año de la XVPCA (datos abiertos, con unos días de retraso), cargado por tandas.
- Previsto: archivo del modelo CAMS en cada estación (Open-Meteo Air Quality).
Se prueba con los últimos 30 días y cada contaminante se usa solo si mejora al modelo.
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import sklearn, mae, pesos  # noqa: E402

T0 = time.time()
TZ = ZoneInfo("Europe/Madrid")
D = os.path.join("datos", "aire_region")
OUT = "aire_region.json"
CONT = {"o3": ("O3", "ozone"), "no2": ("NO2", "nitrogen_dioxide"), "pm10": ("PM10", "pm10"), "pm25": ("PM2.5", "pm2_5")}
EAQI = {"pm25": [10, 20, 25, 50, 75], "pm10": [20, 40, 50, 100, 150], "no2": [40, 90, 120, 230, 340], "o3": [50, 100, 130, 240, 380]}
ahora = datetime.now(timezone.utc)
hoy = ahora.astimezone(TZ).date()
os.makedirs(D, exist_ok=True)


def get(url, timeout=120):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception:
            if i == 2:
                raise
            time.sleep(6 * (i + 1))


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, o):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, separators=(",", ":"))


def nivel(c, v):
    for i, lim in enumerate(EAQI[c]):
        if v < lim:
            return i
    return 5


prev = cargar(OUT, {})
E = cargar(os.path.join(D, "estado.json"), {})
if prev.get("trainedOn") == hoy.isoformat() and E.get("relleno") and prev.get("metrics") and (ahora - datetime.fromisoformat(prev["updated"])).total_seconds() < 3600:
    print("Aire de Cataluña: hecho hace poco"); sys.exit(0)

# se guarda por meses (un archivo por mes), así cada día solo cambia el del mes actual y el repositorio no crece de más
def por_meses(carp):
    out = {}
    if os.path.isdir(carp):
        for f in sorted(os.listdir(carp)):
            for s_, hh in cargar(os.path.join(carp, f), {}).items():
                out.setdefault(s_, {}).update(hh)
    return out


def guardar_meses(carp, X, meses):
    os.makedirs(carp, exist_ok=True)
    for mes in meses:
        guardar(os.path.join(carp, mes + ".json"), {s_: {k: v for k, v in hh.items() if k.startswith(mes)} for s_, hh in X.items()
                                                   if any(k.startswith(mes) for k in hh)})
    for f in os.listdir(carp):  # fuera los meses de hace más de 13
        if f[:7] < (ahora - timedelta(days=400)).strftime("%Y-%m"):
            os.remove(os.path.join(carp, f))


O = por_meses(os.path.join(D, "medido"))            # {estación: {hora UTC: {o3,…}}}
tocados_o = set()
EST = cargar(os.path.join(D, "estaciones.json"), {})  # {estación: {name, lat, lon}}


def coord(v, lo, hi):
    """la XVPCA da a veces las coordenadas sin la coma (42003307 = 42,003307): se corre la coma hasta que cuadre"""
    v = float(v)
    while abs(v) > hi:
        v /= 10.0
    return v if lo <= v <= hi else None


for s_, e_ in list(EST.items()):
    la, lo_ = coord(e_["lat"], 40.0, 43.5), coord(e_["lon"], -0.5, 3.5)
    if la is None or lo_ is None:
        del EST[s_]
    else:
        e_["lat"], e_["lon"] = la, lo_
# 1) medido, de más reciente a más antiguo (45 días por tanda), hasta un año; cada día se añade lo último
try:
    tandas = []
    if E.get("ultimo") != hoy.isoformat():
        tandas.append((hoy - timedelta(days=12), hoy))
    if not E.get("relleno"):
        fin = date.fromisoformat(E["hasta"]) if E.get("hasta") else hoy - timedelta(days=12)
        tandas.append((max(hoy - timedelta(days=365), fin - timedelta(days=45)), fin))
    for a, b in tandas:
        w = "data >= '%sT00:00:00' AND data < '%sT00:00:00' AND contaminant in('O3','NO2','PM10','PM2.5')" % (a.isoformat(), b.isoformat())
        off, n = 0, 0
        while True:
            filas = get("https://analisi.transparenciacatalunya.cat/resource/tasf-thgu.json?" + urllib.parse.urlencode(
                {"$where": w, "$limit": 50000, "$offset": off, "$order": "data"}), 180)
            inv = {g: c for c, (g, _) in CONT.items()}
            for f in filas:
                c, s = inv.get(f.get("contaminant")), f.get("codi_eoi")
                if not c or not s:
                    continue
                if s not in EST and f.get("latitud") and f.get("longitud"):
                    la, lo_ = coord(f["latitud"], 40.0, 43.5), coord(f["longitud"], -0.5, 3.5)
                    if la is not None and lo_ is not None:
                        EST[s] = {"name": f.get("nom_estacio"), "lat": la, "lon": lo_, "tipus": f.get("tipus_estacio") or ""}
                dia = date.fromisoformat(f["data"][:10])
                for h in range(1, 25):
                    v = f.get("h%02d" % h)
                    if v in (None, ""):
                        continue
                    t = datetime(dia.year, dia.month, dia.day, h - 1, tzinfo=TZ).astimezone(timezone.utc)
                    O.setdefault(s, {}).setdefault(t.strftime("%Y-%m-%dT%H"), {})[c] = float(v); n += 1
                    tocados_o.add(t.strftime("%Y-%m"))
            if len(filas) < 50000:
                break
            off += 50000
        print("Aire medido (Cataluña) %s → %s: %d valores" % (a, b, n))
        if b != hoy:
            E["hasta"] = a.isoformat()
            if a <= hoy - timedelta(days=365):
                E["relleno"] = True
        else:
            E["ultimo"] = hoy.isoformat()
except Exception as e:
    print("Aire medido (Cataluña): se sigue en la próxima (%s)" % e)
lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H")
O = {s: {k: v for k, v in hh.items() if k >= lim} for s, hh in O.items()}
guardar_meses(os.path.join(D, "medido"), O, tocados_o); guardar(os.path.join(D, "estaciones.json"), EST); guardar(os.path.join(D, "estado.json"), E)
print("Aire (Cataluña): %d estaciones" % len(EST))

# 2) modelo CAMS en cada estación: el año entero una vez por estación y luego lo nuevo cada día
P = por_meses(os.path.join(D, "modelo"))
HASTA = cargar(os.path.join(D, "modelo_hasta.json"), {})
tocados_p = set()
VARS = ",".join(v for _, v in CONT.values())
ids = sorted(EST)
for g in range(0, len(ids), 10):
    if time.time() - T0 > 300:
        break
    grupo = ids[g:g + 10]
    falta = [s for s in grupo if HASTA.get(s) != hoy.isoformat()]
    if not falta:
        continue
    desde = min(date.fromisoformat(HASTA.get(s) or (hoy - timedelta(days=366)).isoformat()) for s in falta) - timedelta(days=1)
    q = {"latitude": ",".join(str(EST[s]["lat"]) for s in falta), "longitude": ",".join(str(EST[s]["lon"]) for s in falta),
         "hourly": VARS, "timezone": "UTC", "start_date": desde.isoformat(), "end_date": (hoy + timedelta(days=3)).isoformat()}
    try:
        r = get("https://air-quality-api.open-meteo.com/v1/air-quality?" + urllib.parse.urlencode(q), 180)
    except Exception as e:
        print("Modelo del aire falló:", e); continue
    for s, loc in zip(falta, r if isinstance(r, list) else [r]):
        hh = loc["hourly"]; p = P.setdefault(s, {})
        for i, t in enumerate(hh["time"]):
            p[t[:13]] = [hh[v][i] for _, v in CONT.values()]; tocados_p.add(t[:7])
        HASTA[s] = hoy.isoformat()
guardar_meses(os.path.join(D, "modelo"), P, tocados_p); guardar(os.path.join(D, "modelo_hasta.json"), HASTA)


def rasgos(s, k, m):
    if any(v is None for v in m):
        return None
    t = datetime.fromisoformat(k + ":00+00:00"); doy = 2 * math.pi * t.timetuple().tm_yday / 365.25; hr = 2 * math.pi * t.hour / 24
    e = EST[s]; tp = e.get("tipus", "").lower()
    return m + [math.sin(hr), math.cos(hr), math.sin(doy), math.cos(doy), e["lat"], e["lon"],
                1.0 if "tr" in tp else 0.0, 1.0 if "ind" in tp else 0.0, 1.0 if ("fons" in tp or "fondo" in tp or "back" in tp) else 0.0]


# 3) IA por contaminante
res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": hoy.isoformat(), "metrics": {}, "stations": {}}
sk = sklearn()
corte = (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H")
modelos = {}
for j, c in enumerate(CONT):
    F = []
    for s, hh in O.items():
        p = P.get(s) or {}
        for k, v in hh.items():
            if c in v and k in p:
                x = rasgos(s, k, p[k])
                if x:
                    F.append((k, x, v[c], x[j]))
    F.sort()
    if len(F) > 400000:
        F = [f for i_, f in enumerate(F) if f[0] >= corte or i_ % (len(F) // 400000 + 1) == 0]
    ent = [f for f in F if f[0] < corte]; pru = [f for f in F if f[0] >= corte]
    if not sk or len(ent) < 5000 or len(pru) < 1000:
        print("Aire IA %s: aprendiendo (%d/%d)" % (c, len(ent), len(pru))); continue
    mk = lambda: sk.HistGradientBoostingRegressor(max_iter=250, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=40, l2_regularization=1.0)
    m = mk(); m.fit([f[1] for f in ent], [f[2] for f in ent], sample_weight=pesos(ent))
    e_ia = mae([float(v) for v in m.predict([f[1] for f in pru])], [f[2] for f in pru])
    e_mod = mae([f[3] for f in pru], [f[2] for f in pru])
    usa = e_ia < e_mod
    res["metrics"][c] = {"mae_model": round(e_mod, 1), "mae_ia": round(e_ia, 1), "use": bool(usa), "test": len(pru)}
    print("Aire IA %s (Cataluña): modelo ±%.1f → IA ±%.1f µg/m³%s" % (c, e_mod, e_ia, "" if usa else " (no se usa)"))
    if usa:
        mf = mk(); mf.fit([f[1] for f in F], [f[2] for f in F], sample_weight=pesos(F)); modelos[c] = mf

# 4) ahora y próximas 48 h en cada estación: concentración corregida y nivel del índice europeo
ak = ahora.strftime("%Y-%m-%dT%H")
if modelos:
    for s in EST:
        p = P.get(s) or {}
        ks = sorted(k for k in p if not k.startswith("_") and k >= ak)[:48]
        X = [(k, rasgos(s, k, p[k])) for k in ks]
        X = [(k, x) for k, x in X if x]
        if not X:
            continue
        col = {}
        for j, c in enumerate(CONT):
            col[c] = [float(v) for v in modelos[c].predict([x for _, x in X])] if c in modelos else [x[j] for _, x in X]
        horas = []
        for n, (k, x) in enumerate(X):
            v = {c: max(0.0, round(col[c][n], 1)) for c in CONT}
            lv = max(nivel(c, v[c]) for c in CONT)
            horas.append({"t": k + ":00Z", "lvl": lv, **v})
        res["stations"][s] = {"name": EST[s]["name"], "lat": EST[s]["lat"], "lon": EST[s]["lon"], "hours": horas}
    print("Aire (Cataluña): previsión corregida en %d estaciones" % len(res["stations"]))
guardar(OUT, res)
