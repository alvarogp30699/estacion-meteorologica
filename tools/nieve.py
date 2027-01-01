#!/usr/bin/env python3
"""Cota de nieve y nieve en Cataluña → nieve.json

- Cota de nieve prevista (próximos 3 días) en 5 zonas de montaña: se calcula con la altura de la isoterma de
  0 °C de los modelos menos 300 m (regla habitual), solo en las horas en que llueve o nieva.
- IA de nieve nueva: aprende con el espesor de nieve que miden las estaciones de Meteocat (variable 38,
  «gruix de neu») frente a la nieve que daba el modelo. Da la probabilidad de que caigan ≥ 2 cm cada día
  en cada estación. Solo se usa si acierta más que el modelo; mientras, la app enseña solo lo del modelo.
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import sinop, sklearn, pesos  # noqa: E402

T0 = time.time()
D = os.path.join("datos", "nieve")
OUT = "nieve.json"
ahora = datetime.now(timezone.utc)
hoy = ahora.date()
os.makedirs(D, exist_ok=True)
ZONAS = [  # nombre, lat, lon (un punto alto de cada zona)
    ("Pirineo occidental (Val d'Aran)", 42.70, 0.85), ("Pirineo central (Pallars)", 42.50, 1.20),
    ("Pirineo oriental (Cerdanya/Ripollès)", 42.38, 2.05), ("Prepirineo y Montseny", 41.95, 1.70),
    ("Ports y Prades (Tarragona)", 40.85, 0.30)]
# para la app: zona más cercana a cada punto (Prades también cuenta como «Tarragona»)
ZONAS_APP = [(z[0], z[1], z[2]) for z in ZONAS] + [("Ports y Prades (Tarragona)", 41.33, 1.00)]


def leer(url, timeout=90):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            if i == 2 or "400" in str(e):
                raise
            time.sleep(8 * (i + 1))


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, x):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(x, f, ensure_ascii=False, separators=(",", ":"))


prev = cargar(OUT, {})
if prev.get("updated") and (ahora - datetime.fromisoformat(prev["updated"])).total_seconds() < 3 * 3600:
    print("Nieve: hecha hace poco"); sys.exit(0)

res = {"updated": ahora.isoformat(timespec="seconds"), "zones": [], "zones_app": [{"name": z[0], "lat": z[1], "lon": z[2]} for z in ZONAS_APP]}

# 1) cota de nieve prevista en cada zona
HV = "precipitation,snowfall,freezing_level_height,temperature_2m"
for nom, lat, lon in ZONAS:
    try:
        h = leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(
            {"latitude": lat, "longitude": lon, "hourly": HV, "timezone": "Europe/Madrid", "forecast_days": 3}))["hourly"]
    except Exception as e:
        print("Nieve: previsión de", nom, "falló:", e); continue
    dias = {}
    for i, t in enumerate(h["time"]):
        pr, fl = h["precipitation"][i], h["freezing_level_height"][i]
        d = dias.setdefault(t[:10], {"cota": None, "snow": 0.0, "pr": 0.0})
        if pr is not None:
            d["pr"] += pr
        if h["snowfall"][i]:
            d["snow"] += h["snowfall"][i]
        if pr is not None and pr >= 0.2 and fl is not None:
            c = max(0, fl - 300)
            d["cota"] = c if d["cota"] is None else min(d["cota"], c)
    res["zones"].append({"name": nom, "lat": lat, "lon": lon, "days": [
        {"d": k, "cota": (int(round(v["cota"] / 100.0)) * 100 if v["cota"] is not None else None), "snow_cm": round(v["snow"], 1), "pr": round(v["pr"], 1)}
        for k, v in sorted(dias.items())]})
    print("Cota de nieve", nom, [(k[5:], v["cota"] and int(v["cota"]), round(v["snow"], 1)) for k, v in sorted(dias.items())])

# 2) medido: espesor de nieve de las estaciones (variable 38), diario (máximo), un año la primera vez
O = cargar(os.path.join(D, "obs.json"), {})
est = O.get("_est", {})
try:
    desde = datetime.fromisoformat(O["_hasta"]) if O.get("_hasta") else ahora - timedelta(days=365)
    while desde < ahora - timedelta(hours=1) and time.time() - T0 < 200:
        hasta = min(ahora, desde + timedelta(days=60))
        q = urllib.parse.urlencode({"$select": "codi_estacio, data_lectura, valor_lectura",
                                    "$where": "codi_variable='38' AND data_lectura >= '%s' AND data_lectura < '%s'" % (desde.strftime("%Y-%m-%dT%H:%M:%S"), hasta.strftime("%Y-%m-%dT%H:%M:%S")),
                                    "$limit": 200000})
        n = 0
        for r in leer("https://analisi.transparenciacatalunya.cat/resource/nzvn-apee.json?" + q, 240):
            try:
                v = float(r["valor_lectura"])
            except (KeyError, ValueError):
                continue
            if 0 <= v < 1000:
                s = O.setdefault(r["codi_estacio"], {}); k = r["data_lectura"][:10]
                s[k] = max(s.get(k, 0.0), v); n += 1
        print("Nieve medida: %s → %s, %d lecturas" % (desde.date(), hasta.date(), n))
        desde = hasta; O["_hasta"] = desde.isoformat()
except Exception as e:
    print("Nieve medida: se sigue en la próxima (%s)" % e)
# coordenadas de las estaciones con nieve
if any(k for k in O if not k.startswith("_") and k not in est):
    try:
        falta = [k for k in O if not k.startswith("_") and k not in est]
        q = urllib.parse.urlencode({"$where": "codi_estacio in(%s)" % ",".join("'%s'" % k for k in falta), "$limit": 500})
        for r in leer("https://analisi.transparenciacatalunya.cat/resource/yqwd-vj5e.json?" + q, 60):
            est[r["codi_estacio"]] = {"name": r.get("nom_estacio"), "lat": float(r["latitud"]), "lon": float(r["longitud"]), "alt": float(r.get("altitud") or 1500)}
    except Exception as e:
        print("Nieve: coordenadas de estaciones fallaron:", e)
O["_est"] = est
guardar(os.path.join(D, "obs.json"), O)
print("Nieve: %d estaciones miden espesor de nieve" % len(est))

# 3) previsto: archivo de previsiones de esas estaciones (una vez) + la previsión diaria que se va guardando
P = cargar(os.path.join(D, "prev.json"), {})
DV = "snowfall_sum,precipitation_sum,temperature_2m_max,temperature_2m_min"
for c, e in est.items():
    if time.time() - T0 > 380:
        break
    p = P.setdefault(c, {})
    try:
        if not p.get("_relleno"):
            d = leer("https://historical-forecast-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(
                {"latitude": e["lat"], "longitude": e["lon"], "elevation": e["alt"], "daily": DV, "timezone": "Europe/Madrid",
                 "start_date": (hoy - timedelta(days=365)).isoformat(), "end_date": (hoy - timedelta(days=1)).isoformat()}))["daily"]
            for i, t in enumerate(d["time"]):
                v = [d[x][i] for x in DV.split(",")]
                if None not in v:
                    p[t] = v
            p["_relleno"] = True
        if p.get("_hoy") != hoy.isoformat():
            d = leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(
                {"latitude": e["lat"], "longitude": e["lon"], "elevation": e["alt"], "daily": DV, "timezone": "Europe/Madrid", "forecast_days": 4}))["daily"]
            p["_fut"] = {t: [d[x][i] for x in DV.split(",")] for i, t in enumerate(d["time"])}
            p["_hoy"] = hoy.isoformat()
    except Exception as ex:
        print("Nieve: previsión de", c, "falló:", ex)
guardar(os.path.join(D, "prev.json"), P)


def rasgos(e, d, v):
    sf, pr, tx, tn = v
    doy = date.fromisoformat(d).timetuple().tm_yday
    return [sf, pr, tx, tn, e["alt"] / 1000.0, e["lat"], e["lon"], math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + sinop(d)


# 4) IA: ¿caen ≥ 2 cm nuevos ese día? (subida del espesor medido respecto al día antes)
filas = []
for c, e in est.items():
    s, p = O.get(c, {}), P.get(c, {})
    for d, v in p.items():
        if d.startswith("_"):
            continue
        ayer = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
        if d in s and ayer in s:
            filas.append((d + c, rasgos(e, d, v), 1 if s[d] - s[ayer] >= 2 else 0, v[0]))
filas.sort()
casos = sum(f[2] for f in filas)
res.update({"stations": len(est), "days": len(filas), "snow_days": casos})
if len(filas) > 1500 and casos >= 25:
    corte = (hoy - timedelta(days=60)).isoformat()
    ent = [f for f in filas if f[0][:10] < corte]; pru = [f for f in filas if f[0][:10] >= corte]
    if len(pru) >= 200 and sum(f[2] for f in pru) >= 3:
        sk = sklearn()
        C = lambda: sk.HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=20, l2_regularization=1.0)
        m = C(); m.fit([f[1] for f in ent], [f[2] for f in ent], sample_weight=pesos(ent))
        pp = m.predict_proba([f[1] for f in pru])[:, 1]
        e_ia = sum((a - f[2]) ** 2 for a, f in zip(pp, pru)) / len(pru)
        base = sum(((1.0 if f[3] >= 2 else 0.0) - f[2]) ** 2 for f in pru) / len(pru)
        res.update({"brier_ia": round(float(e_ia), 4), "brier_model": round(base, 4), "use": bool(e_ia < base)})
        print("IA de nieve nueva: modelo %.4f → IA %.4f (Brier)%s" % (base, e_ia, "" if e_ia < base else " (no se usa)"))
        if e_ia < base:
            mf = C(); mf.fit([f[1] for f in filas], [f[2] for f in filas], sample_weight=pesos(filas))
            res["prob"] = {}
            for c, e in est.items():
                fut = P.get(c, {}).get("_fut") or {}
                pr = {d: round(float(mf.predict_proba([rasgos(e, d, v)])[0][1]), 2) for d, v in fut.items() if d >= hoy.isoformat() and None not in v}
                if pr:
                    res["prob"][c] = {"name": e.get("name"), "lat": e["lat"], "lon": e["lon"], "alt": e["alt"], "p": pr}
else:
    print("IA de nieve nueva: aprendiendo (%d días-estación, %d con nevada)" % (len(filas), casos))
guardar(OUT, res)
