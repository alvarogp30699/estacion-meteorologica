#!/usr/bin/env python3
"""IA de tormentas de los aeropuertos de Cataluña → tormentas.json (hecha a partir de la de niebla)

No usa los rayos del satélite (no hay clave de EUMETSAT): aprende con los METAR de Reus, Barcelona, Girona,
Sabadell y Lleida, que marcan «TS» cuando hay tormenta en el aeropuerto o cerca. Una IA para todos
(con la posición de cada uno) que da la probabilidad de tormenta hora a hora las próximas 48 h.
- Medido: METAR de un año (archivo de la Universidad de Iowa), tormenta = «TS» en el tiempo presente.
- Previsto: archivo histórico de previsiones (CAPE, índice de elevación, lluvia, nubes, humedad, rachas, código).
Se usa solo si acierta más que el código de tormenta del modelo.
"""
import csv, io, json, math, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import sklearn, pesos  # noqa: E402

AER = [("LERS", "Reus", 41.147, 1.167, 71, 8), ("LEBL", "Barcelona", 41.297, 2.078, 4, 1), ("LEGE", "Girona", 41.901, 2.760, 143, 25),
       ("LELL", "Sabadell", 41.521, 2.105, 148, 15), ("LEDA", "Lleida-Alguaire", 41.728, 0.535, 350, 110)]
D = os.path.join("datos", "tormentas")
OUT = "tormentas.json"
CAMPOS = ["cape", "lifted_index", "precipitation", "cloud_cover", "relative_humidity_2m", "temperature_2m", "dew_point_2m", "wind_gusts_10m", "weather_code"]
T0 = time.time()


def leer(url, t=120):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=t) as r:
                return r.read()
        except Exception as e:
            if i == 2:
                raise
            time.sleep(10 * (i + 1))


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, o):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    json.dump(o, open(p, "w", encoding="utf-8"), separators=(",", ":"))


ahora = datetime.now(timezone.utc)
est = cargar(os.path.join(D, "estado.json"), {})
prev = cargar(OUT, {})


def metar_ahora():
    """tiempo presente ahora en cada aeropuerto (último METAR): ¿hay tormenta?"""
    out = {}
    try:
        d = json.loads(leer("https://aviationweather.gov/api/data/metar?ids=" + ",".join(a[0] for a in AER) + "&format=json&hours=2"))
    except Exception as e:
        print("METAR actual falló:", e); return out
    for m in sorted(d, key=lambda x: x.get("reportTime", "")):
        raw = m.get("rawOb") or ""; icao = m.get("icaoId")
        if "CAVOK" in raw:
            v = 10.0
        else:
            g = re.search(r"\s(\d{4})(?:NDV)?\s", raw.split(" RMK")[0])
            if g:
                v = 10.0 if g.group(1) == "9999" else int(g.group(1)) / 1000.0
            else:
                try:
                    v = min(10.0, float(str(m.get("visib", "")).replace("+", "")) * 1.609)
                except ValueError:
                    continue
        wx = m.get("wxString") or ""
        out[icao] = {"t": m.get("reportTime", "")[:16] + "Z", "km": round(v, 2), "wx": wx, "ts": "TS" in wx}
    return out


AHORA = metar_ahora()
if prev.get("trainedOn") == ahora.date().isoformat() and prev.get("hours") and prev.get("cv") == 1 and (ahora - datetime.fromisoformat(prev["updated"])).total_seconds() < 6 * 3600:
    prev["now"] = AHORA or prev.get("now", {})
    guardar(OUT, prev)
    print("IA de tormentas de los aeropuertos: hecha hace poco; solo se actualiza lo medido ahora:", {k: v["wx"] or "-" for k, v in AHORA.items()})
    sys.exit(0)

filas = []
for icao, nom, lat, lon, alt, costa in AER:
    if time.time() - T0 > 400:
        break
    # 1) METAR (un año la primera vez; luego los últimos 3 días)
    mp = os.path.join(D, icao + "_metar.json"); M = cargar(mp, {})
    a = ahora - timedelta(days=365 if not M else 3)
    q = urllib.parse.urlencode({"station": icao, "data": ["wxcodes"], "year1": a.year, "month1": a.month, "day1": a.day,
                                "year2": ahora.year, "month2": ahora.month, "day2": ahora.day, "tz": "Etc/UTC", "format": "onlycomma",
                                "latlon": "no", "missing": "M", "trace": "T", "report_type": "3"}, doseq=True)
    try:
        for r in csv.DictReader(io.StringIO(leer("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?" + q, 240).decode("utf-8", "replace"))):
            wx = r.get("wxcodes") or ""
            if wx == "M":
                wx = ""
            h = r["valid"].replace(" ", "T")[:13] + ":00Z"
            f = 1 if "TS" in wx else 0       # tormenta en el aeropuerto o en sus alrededores (TS, VCTS, TSRA…)
            M[h] = max(M.get(h, 0), f)
        lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H")
        M = {k: v for k, v in M.items() if k >= lim}
        guardar(mp, M)
    except Exception as e:
        print("METAR", icao, "falló:", e)
    # 2) previsión histórica de esas horas (desde donde se quedó)
    pp = os.path.join(D, icao + "_prev.json"); P = cargar(pp, {})
    ini = (max(P)[:10] if P else (ahora - timedelta(days=365)).date().isoformat())
    a0, fin = date.fromisoformat(ini), (ahora - timedelta(days=1)).date()
    while a0 <= fin and time.time() - T0 < 400:
        b0 = min(a0 + timedelta(days=120), fin)
        q = {"latitude": lat, "longitude": lon, "hourly": ",".join(CAMPOS), "timezone": "UTC", "start_date": a0.isoformat(), "end_date": b0.isoformat()}
        try:
            hh = json.loads(leer("https://historical-forecast-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)))["hourly"]
            for i, t in enumerate(hh["time"]):
                vals = [(hh.get(c) or [None] * (i + 1))[i] for c in CAMPOS]
                if vals[0] is not None and vals[2] is not None:
                    P[t[:13] + ":00Z"] = vals
        except Exception as e:
            print("Previsión histórica (tormentas)", icao, "falló:", e); break
        a0 = b0 + timedelta(days=1)
    guardar(pp, P)
    casos = 0
    for k, vals in P.items():
        if k in M:
            t = datetime.fromisoformat(k.replace("Z", "+00:00"))
            filas.append((k + "|" + icao, None, M[k], (vals, t, lat, lon, alt, costa)))
            casos += M[k]
    print("Tormentas %s (%s): %d horas con medido y previsto, %d con tormenta" % (nom, icao, sum(1 for k in P if k in M), casos))


COSTA = [(40.52, 0.51), (40.56, 0.66), (40.62, 0.75), (40.70, 0.87), (40.79, 0.75), (40.86, 0.80), (40.93, 0.88),
         (41.00, 0.97), (41.05, 1.05), (41.07, 1.14), (41.08, 1.22), (41.11, 1.26), (41.12, 1.35), (41.15, 1.45),
         (41.18, 1.55), (41.20, 1.65), (41.23, 1.80), (41.27, 2.00), (41.38, 2.19), (41.45, 2.25), (41.54, 2.45), (41.65, 2.75),
         (41.67, 2.80), (41.72, 2.93), (41.85, 3.13), (42.12, 3.13), (42.26, 3.18), (42.29, 3.28), (42.43, 3.16)]


def costa_km(lat, lon):
    return min(math.hypot((lat - a) * 111.0, (lon - b) * 111.0 * math.cos(math.radians(lat))) for a, b in COSTA)


def rasgos(vals, t, lat, lon, alt, costa):
    cape, li, pr, cl, hr, tt, td, g, wc = [(0.0 if v is None else v) for v in vals]
    hora = 2 * math.pi * t.hour / 24; doy = 2 * math.pi * t.timetuple().tm_yday / 365.25
    return [math.log1p(max(0.0, cape)), li, math.log1p(max(0.0, pr)), cl, hr, tt, tt - td, g, 1.0 if wc >= 95 else 0.0,
            math.sin(hora), math.cos(hora), math.sin(doy), math.cos(doy), lat, lon, alt / 100.0, costa / 10.0]


filas = sorted((k, rasgos(*x), y, x) for k, _, y, x in filas)
res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": ahora.date().isoformat(), "now": AHORA,
       "airports": [{"id": a[0], "name": a[1], "lat": a[2], "lon": a[3]} for a in AER], "cv": 1, "hours": len(filas), "storm_hours": sum(f[2] for f in filas)}
if len(filas) > 2000 and res["storm_hours"] >= 30:
    # las tormentas son raras y casi todas de verano: se prueba dejando fuera cada mes por turnos (todo el año)
    sk = sklearn()
    C = lambda: sk.HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=30, l2_regularization=1.0)
    e_ia = base = 0.0; n_pru = 0
    for mes in sorted({f[0][:7] for f in filas}):
        ent = [f[:3] for f in filas if f[0][:7] != mes]; pru = [f for f in filas if f[0][:7] == mes]
        m = C(); m.fit([f[1] for f in ent], [f[2] for f in ent], sample_weight=pesos(ent))
        pp = m.predict_proba([f[1] for f in pru])[:, 1]
        e_ia += float(sum((p - f[2]) ** 2 for p, f in zip(pp, pru)))
        base += sum(((1.0 if (f[3][0][8] or 0) >= 95 else 0.0) - f[2]) ** 2 for f in pru); n_pru += len(pru)
        if time.time() - T0 > 420:
            break
    e_ia /= max(1, n_pru); base /= max(1, n_pru)
    metodo = "árboles"
    mf = C(); mf.fit([f[1] for f in filas], [f[2] for f in filas], sample_weight=pesos(filas))
    fn = lambda x: float(mf.predict_proba([x])[0][1])
    res.update({"brier_ia": round(e_ia, 5), "brier_model": round(base, 5), "method": metodo, "use": bool(e_ia < base)})
    print("IA de tormentas de los aeropuertos: modelo %.5f → IA %.5f (Brier, dejando fuera cada mes)%s" % (base, e_ia, "" if e_ia < base else " (no se usa)"))
    if e_ia < base:
        res["prob"] = {}
        for icao, nom, lat, lon, alt, costa in AER:
            q = {"latitude": lat, "longitude": lon, "hourly": ",".join(CAMPOS), "timezone": "UTC", "forecast_days": 3}
            try:
                hh = json.loads(leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)))["hourly"]
            except Exception as e:
                print("Previsión de tormentas", icao, "falló:", e); continue
            pr = {}
            for i, t in enumerate(hh["time"]):
                vals = [(hh.get(c) or [None] * (i + 1))[i] for c in CAMPOS]
                tt = datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
                if vals[0] is None or vals[2] is None or not (ahora - timedelta(hours=1) <= tt <= ahora + timedelta(hours=48)):
                    continue
                pr[t[:13] + ":00Z"] = round(fn(rasgos(vals, tt, lat, lon, alt, costa)), 3)
            res["prob"][icao] = pr
else:
    print("IA de tormentas de los aeropuertos: aprendiendo (%d horas, %d con tormenta)" % (len(filas), res["storm_hours"]))
guardar(OUT, res)
