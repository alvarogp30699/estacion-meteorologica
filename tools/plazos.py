#!/usr/bin/env python3
"""IA por plazos para Salou (días 2 a 7) y tendencia de los días 8 a 14 → plazos.json.

La IA principal de Salou aprende con lo que los modelos preveían el día antes (plazo 1). A más días vista
los modelos fallan de otra manera, así que aquí se entrena una corrección para cada plazo (2…7 días) con el
archivo de Open-Meteo de lo que preveía cada modelo 2, 3… 7 días antes, contra lo medido en Salou (media
de Tarragona y Cambrils). Se prueba en los últimos 60 días: solo se usa en los plazos en que mejora.
Además se guarda el error real de cada plazo (para enseñar en la app lo fiable que es cada día).

Tendencia 8–14 días: conjunto de 51 escenarios del ECMWF (ensemble). Para cada día: temperatura media de los
escenarios frente a lo normal del clima de Salou y qué parte de los escenarios da más frío / más calor.
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import LAT, LON, MODELOS, NOMBRE, elegir, mae  # noqa: E402

TZ = ZoneInfo("Europe/Madrid")
OUT = "plazos.json"
CACHE = os.path.join("datos", "plazos_archivo.json")
PLAZOS = list(range(2, 8))
PRUEBA = 60
T0 = time.time()


def get(url, t=120):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    for intento in range(4):
        try:
            with urllib.request.urlopen(req, timeout=t) as r:
                return json.load(r)
        except Exception as e:
            if intento == 3:
                raise
            print("  reintento", intento + 1, e)
            time.sleep(10 * (intento + 1))


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


ahora = datetime.now(timezone.utc)
hoy = ahora.astimezone(TZ).date()
prev = cargar(OUT, {})
if prev.get("trainedOn") == hoy.isoformat() and prev.get("days") and prev.get("sin") == 2:
    print("IA por plazos: ya hecha hoy")
    sys.exit(0)

# ------------------------------------------------ 1) medido en Salou (media de Tarragona y Cambrils)
X = cargar(os.path.join("datos", "dias_xema.json"), {})
real = {}
for d_, a in (X.get("XE") or {}).items():
    b = (X.get("U6") or {}).get(d_)
    if a.get("tmax") is None or a.get("tmin") is None:
        continue
    if b and b.get("tmax") is not None and b.get("tmin") is not None:
        real[d_] = ((a["tmax"] + b["tmax"]) / 2, (a["tmin"] + b["tmin"]) / 2)
    else:
        real[d_] = (a["tmax"], a["tmin"])
print("IA por plazos: %d días medidos en Salou" % len(real))

# ------------------------------------------------ 2) archivo: máx/mín diarias de cada modelo a cada plazo
C = cargar(CACHE, {})
arch = C.get("dias") or {}          # {fecha: {"2": {modelo: [max, min]}, ...}}
ini = date(2025, 1, 1)
fin = hoy - timedelta(days=1)
if arch:
    ini = max(ini, date.fromisoformat(max(arch)) - timedelta(days=3))
VARS = ["temperature_2m_previous_day%d" % k for k in PLAZOS]
a_ = ini
while a_ <= fin:
    b_ = min(a_ + timedelta(days=75), fin)
    q = {"latitude": LAT, "longitude": LON, "hourly": ",".join(VARS), "models": ",".join(MODELOS),
         "timezone": "Europe/Madrid", "start_date": a_.isoformat(), "end_date": b_.isoformat()}
    try:
        h = get("https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))["hourly"]
    except Exception as e:
        print("Archivo por plazos: falló", a_, b_, e)
        break
    acc = {}
    for i, t in enumerate(h["time"]):
        d_ = t[:10]
        for k in PLAZOS:
            for m in MODELOS:
                arr = h.get("temperature_2m_previous_day%d_%s" % (k, m))
                if arr and arr[i] is not None:
                    acc.setdefault(d_, {}).setdefault(str(k), {}).setdefault(m, []).append(arr[i])
    for d_, pk in acc.items():
        arch[d_] = {k: {m: [round(max(v), 1), round(min(v), 1)] for m, v in mm.items() if len(v) >= 20} for k, mm in pk.items()}
    print("Archivo por plazos", a_, b_, "descargado")
    os.makedirs("datos", exist_ok=True)
    json.dump({"dias": arch}, open(CACHE, "w", encoding="utf-8"), separators=(",", ":"))  # se guarda por tramos
    if time.time() - T0 > 300:
        print("Archivo por plazos: se sigue en la próxima vuelta")
        break
    a_ = b_ + timedelta(days=1)
    time.sleep(1)
os.makedirs("datos", exist_ok=True)
json.dump({"dias": arch}, open(CACHE, "w", encoding="utf-8"), separators=(",", ":"))

# ------------------------------------------------ 3) una IA por plazo y variable
import sinoptico  # noqa: E402
SIN = sinoptico.cargar()


def rasgos(vals, d_, k):
    ok = [v for v in vals if v is not None]
    med = sum(ok) / len(ok)
    vals = [med if v is None else v for v in vals]
    sd = math.sqrt(sum((v - med) ** 2 for v in ok) / len(ok))
    doy = 2 * math.pi * date.fromisoformat(d_).timetuple().tm_yday / 365.25
    sn = sinoptico.rasgos(SIN, d_, k) if SIN else None  # borrascas, masa de aire… vistas con k días de antelación
    return vals + [med, sd, math.sin(doy), math.cos(doy)] + (sn or [0.0] * sinoptico.N_RASGOS)


res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": hoy.isoformat(), "station": "Salou (media de Tarragona y Cambrils)",
       "metrics": {}, "days": {}, "trend": [], "sin": 2}
corte = (hoy - timedelta(days=PRUEBA)).isoformat()
fns = {}
margenes = {}
for k in PLAZOS:
    sk = str(k)
    # modelos que tienen archivo a este plazo (Météo-France solo llega a ~4 días)
    cuenta = {m: sum(1 for d_ in arch if m in (arch[d_].get(sk) or {})) for m in MODELOS}
    mods = [m for m in MODELOS if cuenta[m] >= 0.7 * max(1, max(cuenta.values()))]
    for j, q in enumerate(("max", "min")):
        F = []
        for d_ in sorted(arch):
            pk = arch[d_].get(sk) or {}
            if d_ not in real or not any(m in pk for m in mods):
                continue
            vals = [pk[m][j] if m in pk else None for m in mods]
            if sum(v is not None for v in vals) < max(1, len(mods) - 1):
                continue
            F.append((d_, rasgos(vals, d_, k), real[d_][j]))
        ent = [f for f in F if f[0] < corte]
        pru = [f for f in F if f[0] >= corte]
        if len(ent) < 150 or len(pru) < 30:
            print("Plazo %d %s: pocos datos (%d/%d)" % (k, q, len(ent), len(pru)))
            continue
        errs = {m: mae([f[1][i] for f in pru], [f[2] for f in pru]) for i, m in enumerate(mods)}
        mejor = min(errs, key=errs.get)
        e_med = mae([f[1][len(mods)] for f in pru], [f[2] for f in pru])
        # mismo método que las otras IA: regresión, árboles de decisión o la media de los dos (el que mejor vaya)
        fn, metodo, e_ia, cands = elegir(ent, pru, F)
        usa = e_ia < min(errs[mejor], e_med)
        fns[(k, q)] = (fn if usa else None, mods)
        # margen: cuánto se equivoca 8 de cada 10 veces, según lo que discrepan los modelos (poco, normal, mucho)
        errs_abs = sorted(((f[1][len(mods) + 1], abs((fn(f[1]) if usa else f[1][len(mods)]) - f[2])) for f in pru))
        tercio = max(1, len(errs_abs) // 3)
        bins = []
        for b0 in range(3):
            parte = errs_abs[b0 * tercio:(b0 + 1) * tercio] if b0 < 2 else errs_abs[2 * tercio:]
            ee = sorted(e for _, e in parte)
            bins.append([round(parte[-1][0], 2) if parte else 99, round(ee[int(len(ee) * 0.8)] if ee else 1.5, 1)])
        margenes[(k, q)] = bins
        res["metrics"].setdefault(sk, {})[q] = {"margin": margenes[(k, q)], "mae_best": round(errs[mejor], 2), "best": NOMBRE[mejor], "mae_mean": round(e_med, 2),
                                                "mae_ia": round(e_ia, 2), "use": usa, "test_days": len(pru), "models": len(mods), "method": metodo}
        print("Plazo %d días %s: mejor modelo %s ±%.2f · media ±%.2f → IA (%s) ±%.2f%s" % (k, q, NOMBRE[mejor], errs[mejor], e_med, metodo, e_ia, "" if usa else " (no se usa)"))

# ------------------------------------------------ 4) previsión de los días 2 a 7 con la previsión actual
if fns:
    q = {"latitude": LAT, "longitude": LON, "daily": "temperature_2m_max,temperature_2m_min", "models": ",".join(MODELOS),
         "timezone": "Europe/Madrid", "forecast_days": 8}
    try:
        dd = get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))["daily"]
        for i, d_ in enumerate(dd["time"]):
            k = (date.fromisoformat(d_) - hoy).days
            if k not in PLAZOS:
                continue
            out = {"lead": k}
            for j, qq in enumerate(("max", "min")):
                f = fns.get((k, qq))
                if not f or not f[0]:
                    continue
                vals = [(dd.get("temperature_2m_%s_%s" % (qq, m)) or [None] * (i + 1))[i] for m in f[1]]
                if all(v is None for v in vals):
                    continue
                xr = rasgos(vals, d_, k)
                out[qq] = round(f[0](xr), 1)
                sdv = xr[len(f[1]) + 1]
                mb = margenes.get((k, qq)) or []
                for lim_, m80 in mb:
                    if sdv <= lim_:
                        out["m" + qq] = m80; break
                else:
                    if mb: out["m" + qq] = mb[-1][1]
            res["days"][d_] = out
    except Exception as e:
        print("Previsión por plazos: falló", e)

# ------------------------------------------------ 5) tendencia 8–14 días (51 escenarios del ECMWF)
clima = cargar("clima.json", {})
try:
    q = {"latitude": LAT, "longitude": LON, "hourly": "temperature_2m,precipitation", "models": "ecmwf_ifs025",
         "timezone": "Europe/Madrid", "forecast_days": 15}
    e = get("https://ensemble-api.open-meteo.com/v1/ensemble?" + urllib.parse.urlencode(q), 180)["hourly"]
    miembros = [k for k in e if k.startswith("temperature_2m")]
    lluvias = [k for k in e if k.startswith("precipitation")]
    por = {}
    for i, t in enumerate(e["time"]):
        d_ = t[:10]
        s = por.setdefault(d_, {"mx": {}, "mn": {}, "rn": {}})
        for k in miembros:
            v = e[k][i]
            if v is None:
                continue
            s["mx"][k] = max(s["mx"].get(k, -99), v); s["mn"][k] = min(s["mn"].get(k, 99), v)
        for k in lluvias:
            v = e[k][i]
            if v is not None:
                s["rn"][k] = s["rn"].get(k, 0) + v
    for d_ in sorted(por):
        k = (date.fromisoformat(d_) - hoy).days
        if k < 8 or k > 14:
            continue
        s = por[d_]
        if len(s["mx"]) < 20:
            continue
        doy = date.fromisoformat(d_).timetuple().tm_yday - 1
        nmx = (clima.get("mx") or [None] * 366)[min(doy, 364)]
        nmn = (clima.get("mn") or [None] * 366)[min(doy, 364)]
        mx = sorted(s["mx"].values()); mn = sorted(s["mn"].values())
        media = lambda L: sum(L) / len(L)
        tm = (media(mx) + media(mn)) / 2
        nt = (nmx + nmn) / 2 if nmx is not None and nmn is not None else None
        medios = [(s["mx"][k2] + s["mn"][k2]) / 2 for k2 in s["mx"] if k2 in s["mn"]]
        item = {"date": d_, "lead": k, "max": round(media(mx), 1), "min": round(media(mn), 1),
                "max_p10": round(mx[len(mx) // 10], 1), "max_p90": round(mx[len(mx) * 9 // 10], 1), "members": len(mx),
                "rain_prob": round(100 * sum(1 for v in s["rn"].values() if v >= 1) / max(1, len(s["rn"])))}
        if nt is not None:
            item["anom"] = round(tm - nt, 1)
            item["pct_warm"] = round(100 * sum(1 for v in medios if v > nt + 1) / len(medios))
            item["pct_cold"] = round(100 * sum(1 for v in medios if v < nt - 1) / len(medios))
        res["trend"].append(item)
    print("Tendencia 8–14 días:", ", ".join("%s %+.1f°" % (t["date"][5:], t.get("anom", 0)) for t in res["trend"]))
except Exception as ex:
    print("Tendencia: falló", ex)
    res["trend"] = prev.get("trend", [])

if not res["days"] and prev.get("days"):
    res["days"] = prev["days"]; res["trainedOn"] = None
json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("IA por plazos lista en %d s" % (time.time() - T0))
