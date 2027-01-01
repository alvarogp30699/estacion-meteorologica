#!/usr/bin/env python3
"""IA de niebla de los aeropuertos de Cataluña → niebla_region.json

Como la de Salou (que aprende con el METAR de Reus), pero con los aeropuertos que miden visibilidad en
Cataluña: Reus, Barcelona, Girona, Sabadell y Lleida-Alguaire. Una IA para todos (con la posición de cada
uno) que da la probabilidad de niebla hora a hora las próximas 48 h. La app la usa fuera de casa si hay un
aeropuerto a menos de 25 km y si acierta más que la visibilidad del modelo.
- Medido: METAR de un año (archivo de la Universidad de Iowa), niebla = menos de 1 km o «FG».
- Previsto: archivo histórico de previsiones (visibilidad, humedad, rocío, viento, nubes bajas).
"""
import csv, io, json, math, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import sklearn, pesos  # noqa: E402

AER = [("LERS", "Reus", 41.147, 1.167, 71, 8), ("LEBL", "Barcelona", 41.297, 2.078, 4, 1), ("LEGE", "Girona", 41.901, 2.760, 143, 25),
       ("LELL", "Sabadell", 41.521, 2.105, 148, 15), ("LEDA", "Lleida-Alguaire", 41.728, 0.535, 350, 110)]
D = os.path.join("datos", "niebla_region")
OUT = "niebla_region.json"
CAMPOS = ["visibility", "relative_humidity_2m", "dew_point_2m", "temperature_2m", "wind_speed_10m", "cloud_cover_low"]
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
    """visibilidad medida ahora en cada aeropuerto (último METAR)"""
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
        out[icao] = {"t": m.get("reportTime", "")[:16] + "Z", "km": round(v, 2), "wx": wx, "fog": v < 1 or "FG" in wx, "mist": v < 5 or "BR" in wx}
    return out


AHORA = metar_ahora()
if prev.get("trainedOn") == ahora.date().isoformat() and prev.get("prob") and (ahora - datetime.fromisoformat(prev["updated"])).total_seconds() < 6 * 3600:
    prev["now"] = AHORA or prev.get("now", {})
    guardar(OUT, prev)
    print("IA de niebla de los aeropuertos: hecha hace poco; solo se actualiza lo medido ahora:", {k: v["km"] for k, v in AHORA.items()})
    sys.exit(0)

filas = []
for icao, nom, lat, lon, alt, costa in AER:
    if time.time() - T0 > 400:
        break
    # 1) METAR (un año la primera vez; luego los últimos 3 días)
    mp = os.path.join(D, icao + "_metar.json"); M = cargar(mp, {})
    a = ahora - timedelta(days=365 if not M else 3)
    q = urllib.parse.urlencode({"station": icao, "data": ["vsby", "wxcodes"], "year1": a.year, "month1": a.month, "day1": a.day,
                                "year2": ahora.year, "month2": ahora.month, "day2": ahora.day, "tz": "Etc/UTC", "format": "onlycomma",
                                "latlon": "no", "missing": "M", "trace": "T", "report_type": "3"}, doseq=True)
    try:
        for r in csv.DictReader(io.StringIO(leer("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?" + q, 240).decode("utf-8", "replace"))):
            try:
                v = min(10.0, float(r["vsby"]) * 1.609)
            except (ValueError, KeyError):
                continue
            h = r["valid"].replace(" ", "T")[:13] + ":00Z"
            f = 1 if (v < 1.0 or "FG" in (r.get("wxcodes") or "")) else 0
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
                vals = [hh[c][i] for c in CAMPOS]
                if None not in vals:
                    P[t[:13] + ":00Z"] = vals
        except Exception as e:
            print("Previsión histórica", icao, "falló:", e); break
        a0 = b0 + timedelta(days=1)
    guardar(pp, P)
    casos = 0
    for k, vals in P.items():
        if k in M:
            t = datetime.fromisoformat(k.replace("Z", "+00:00"))
            filas.append((k + "|" + icao, None, M[k], (vals, t, lat, lon, alt, costa)))
            casos += M[k]
    print("Niebla %s (%s): %d horas con medido y previsto, %d con niebla" % (nom, icao, sum(1 for k in P if k in M), casos))


COSTA = [(40.52, 0.51), (40.56, 0.66), (40.62, 0.75), (40.70, 0.87), (40.79, 0.75), (40.86, 0.80), (40.93, 0.88),
         (41.00, 0.97), (41.05, 1.05), (41.07, 1.14), (41.08, 1.22), (41.11, 1.26), (41.12, 1.35), (41.15, 1.45),
         (41.18, 1.55), (41.20, 1.65), (41.23, 1.80), (41.27, 2.00), (41.38, 2.19), (41.45, 2.25), (41.54, 2.45), (41.65, 2.75),
         (41.67, 2.80), (41.72, 2.93), (41.85, 3.13), (42.12, 3.13), (42.26, 3.18), (42.29, 3.28), (42.43, 3.16)]


def costa_km(lat, lon):
    return min(math.hypot((lat - a) * 111.0, (lon - b) * 111.0 * math.cos(math.radians(lat))) for a, b in COSTA)


def rasgos(vals, t, lat, lon, alt, costa):
    vis, hr, td, tt, w, cl = vals
    hora = 2 * math.pi * t.hour / 24; doy = 2 * math.pi * t.timetuple().tm_yday / 365.25
    return [math.log10(max(50.0, vis)), hr, tt - td, w, cl, math.sin(hora), math.cos(hora), math.sin(doy), math.cos(doy), lat, lon, alt / 100.0, costa / 10.0]


filas = sorted((k, rasgos(*x), y, x) for k, _, y, x in filas)
res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": ahora.date().isoformat(), "now": AHORA,
       "airports": [{"id": a[0], "name": a[1], "lat": a[2], "lon": a[3]} for a in AER], "hours": len(filas), "fog_hours": sum(f[2] for f in filas)}
if len(filas) > 2000 and res["fog_hours"] >= 30:
    corte = (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H")
    ent = [f[:3] for f in filas if f[0] < corte]; pru = [f[:3] for f in filas if f[0] >= corte]
    base = sum(((1.0 if f[3][0][0] < 1000 else 0.0) - f[2]) ** 2 for f in filas if f[0] >= corte) / max(1, len(pru))
    sk = sklearn()
    C = lambda: sk.HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=30, l2_regularization=1.0)
    m = C(); m.fit([f[1] for f in ent], [f[2] for f in ent], sample_weight=pesos(ent))
    pp = m.predict_proba([f[1] for f in pru])[:, 1]
    e_ia = float(sum((p - f[2]) ** 2 for p, f in zip(pp, pru)) / len(pru))
    metodo = "árboles"
    mf = C(); mf.fit([f[1] for f in filas], [f[2] for f in filas], sample_weight=pesos(filas))
    fn = lambda x: float(mf.predict_proba([x])[0][1])
    res.update({"brier_ia": round(e_ia, 4), "brier_model": round(base, 4), "method": metodo, "use": bool(e_ia < base)})
    print("IA de niebla de los aeropuertos: modelo %.4f → IA %.4f (Brier)%s" % (base, e_ia, "" if e_ia < base else " (no se usa)"))
    if e_ia < base:
        res["prob"] = {}
        for icao, nom, lat, lon, alt, costa in AER:
            q = {"latitude": lat, "longitude": lon, "hourly": ",".join(CAMPOS), "timezone": "UTC", "forecast_days": 3}
            try:
                hh = json.loads(leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)))["hourly"]
            except Exception as e:
                print("Previsión de niebla", icao, "falló:", e); continue
            pr = {}
            for i, t in enumerate(hh["time"]):
                vals = [hh[c][i] for c in CAMPOS]
                tt = datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
                if None in vals or not (ahora - timedelta(hours=1) <= tt <= ahora + timedelta(hours=48)):
                    continue
                pr[t[:13] + ":00Z"] = round(fn(rasgos(vals, tt, lat, lon, alt, costa)), 3)
            res["prob"][icao] = pr
        # rejilla de niebla probable sobre Cataluña (cada 0,15°, cada 3 h las próximas 24 h), solo en tierra
        try:
            la0, lo0, dd_, ny, nx = 40.5, 0.15, 0.15, 14, 20
            pts = [(la0 + i * dd_, lo0 + j * dd_) for i in range(ny) for j in range(nx)]
            alts = []
            for k0 in range(0, len(pts), 100):
                q = urllib.parse.urlencode({"latitude": ",".join("%.3f" % p[0] for p in pts[k0:k0 + 100]), "longitude": ",".join("%.3f" % p[1] for p in pts[k0:k0 + 100])})
                alts += json.loads(leer("https://api.open-meteo.com/v1/elevation?" + q))["elevation"]
            # solo tierra y por debajo de 700 m: la IA ha aprendido con aeropuertos bajos; en la montaña lo que
            # da el modelo son nubes pegadas a las cumbres y sería extrapolar
            tierra = [k for k, a in enumerate(alts) if a is not None and 0 < a <= 700]
            horas = [ahora.replace(minute=0, second=0, microsecond=0) + timedelta(hours=h) for h in range(0, 25, 3)]
            P_ = [[None] * len(pts) for _ in horas]
            for k0 in range(0, len(tierra), 100):
                ks = tierra[k0:k0 + 100]
                q = {"latitude": ",".join("%.3f" % pts[k][0] for k in ks), "longitude": ",".join("%.3f" % pts[k][1] for k in ks),
                     "hourly": ",".join(CAMPOS), "timezone": "UTC", "forecast_days": 2}
                rr = json.loads(leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q)))
                for k, loc in zip(ks, rr if isinstance(rr, list) else [rr]):
                    hh = loc["hourly"]
                    for ti, tt in enumerate(horas):
                        key = tt.strftime("%Y-%m-%dT%H:00")
                        if key in hh["time"]:
                            n_ = hh["time"].index(key)
                            vals = [hh[c][n_] for c in CAMPOS]
                            if None not in vals:
                                P_[ti][k] = int(round(100 * fn(rasgos(vals, tt, pts[k][0], pts[k][1], alts[k], costa_km(*pts[k])))))
                time.sleep(1)
            res["grid"] = {"lat0": la0, "lon0": lo0, "d": dd_, "ny": ny, "nx": nx, "times": [t.strftime("%Y-%m-%dT%H:00Z") for t in horas], "p": P_}
            print("Rejilla de niebla: %d puntos de tierra × %d horas" % (len(tierra), len(horas)))
        except Exception as e:
            print("Rejilla de niebla: falló", e)
else:
    print("IA de niebla de los aeropuertos: aprendiendo (%d horas, %d con niebla)" % (len(filas), res["fog_hours"]))
guardar(OUT, res)
