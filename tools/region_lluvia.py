#!/usr/bin/env python3
"""IA de lluvia de la provincia de Tarragona o de Cataluña → region_lluvia[_cat].json

Como la de Salou: de cada estación, probabilidad de que llueva (≥1 mm) y cantidad del día, aprendiendo cómo
fallan los 4 modelos según el sitio (altura, distancia al mar, posición: el Priorat y el prelitoral recogen
más tormentas que la costa) y la situación sinóptica del día.
- Medido: lluvia diaria de cada estación (Meteocat, la guarda region.py en datos/<zona>/obs, posición 3).
- Previsto: lluvia del día que daba cada modelo el día antes (archivo de Open-Meteo), por lotes.
Se prueba en los últimos 60 días y en estaciones que no ha visto; solo se usa si mejora.
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import MODELOS, mae, sklearn, pesos, sinop  # noqa: E402

TZ = ZoneInfo("Europe/Madrid")
ZONA = os.environ.get("REGION", "tarragona")
CONF = {"tarragona": ("region", "region_lluvia", "region_lluvia.json", date(2025, 1, 1)),
        "cataluna": ("region_cat", "region_lluvia_cat", "region_lluvia_cat.json", date(2025, 7, 1))}[ZONA]
DR, D, OUT, INICIO = os.path.join("datos", CONF[0]), os.path.join("datos", CONF[1]), CONF[2], CONF[3]
LOTE = 10
T0 = time.time()
LIMITE_S = int(os.environ.get("LIMITE_MIN", "4")) * 60


def get(url, t=120):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=t) as r:
                return json.load(r)
        except Exception as e:
            if i == 2:
                raise
            print("  reintento", i + 1, e); time.sleep(10 * (i + 1))


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, o):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    json.dump(o, open(p, "w", encoding="utf-8"), separators=(",", ":"))


def por_mes(carpeta):
    out = {}
    for f in sorted(os.listdir(carpeta)) if os.path.isdir(carpeta) else []:
        for k, v in cargar(os.path.join(carpeta, f), {}).items():
            out.setdefault(k, {}).update(v)
    return out


ahora = datetime.now(timezone.utc)
hoy = ahora.astimezone(TZ).date()
est = cargar(os.path.join(D, "estado.json"), {})
prev_res = cargar(OUT, {})
if prev_res.get("trainedOn") == hoy.isoformat() and prev_res.get("days") and not est.get("cola"):
    print("IA de lluvia de la zona: ya hecha hoy"); sys.exit(0)
ests = cargar(os.path.join(DR, "estaciones.json"), [])
POS = {e["id"]: e for e in ests}
IDS = [e["id"] for e in ests]
if not IDS:
    print("IA de lluvia de la zona: faltan estaciones"); sys.exit(0)

# 1) archivo: lluvia diaria prevista por cada modelo el día antes, por lotes (estaciones × 90 días)
fin = hoy - timedelta(days=1)
if not est.get("cola") and est.get("hasta") != fin.isoformat():
    desde = date.fromisoformat(est["hasta"]) - timedelta(days=3) if est.get("hasta") else INICIO
    cola, a_ = [], desde
    while a_ <= fin:
        b_ = min(a_ + timedelta(days=89), fin)
        for k in range(0, len(IDS), LOTE):
            cola.append([a_.isoformat(), b_.isoformat(), IDS[k:k + LOTE]])
        a_ = b_ + timedelta(days=1)
    est["cola"], est["hasta"] = cola, fin.isoformat()
cola = est.get("cola") or []
hechos = 0
while cola and time.time() - T0 < LIMITE_S:
    a_, b_, ids = cola[0]
    ids = [i for i in ids if i in POS]
    q = {"latitude": ",".join(str(POS[i]["lat"]) for i in ids), "longitude": ",".join(str(POS[i]["lon"]) for i in ids),
         "hourly": "precipitation_previous_day1", "models": ",".join(MODELOS), "timezone": "Europe/Madrid", "start_date": a_, "end_date": b_}
    try:
        h = get("https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q), 150)
    except Exception as e:
        print("Lluvia de la zona: lote falló (%s), se sigue en la próxima vuelta" % e); break
    por_m = {}
    for i, loc in zip(ids, h if isinstance(h, list) else [h]):
        hh = loc["hourly"]; acc = {}
        for n, t in enumerate(hh["time"]):
            for m in MODELOS:
                arr = hh.get("precipitation_previous_day1_" + m)
                if arr and arr[n] is not None:
                    acc.setdefault(t[:10], {}).setdefault(m, []).append(arr[n])
        for d_, mm in acc.items():
            fila = [round(sum(mm[m]), 1) if m in mm and len(mm[m]) >= 20 else None for m in MODELOS]
            if sum(v is not None for v in fila) >= 2:
                por_m.setdefault(d_[:7], {}).setdefault(i, {})[d_] = fila
    for mes, dat in por_m.items():
        p = os.path.join(D, "prev", mes + ".json"); M = cargar(p, {})
        for i, dd in dat.items():
            M.setdefault(i, {}).update(dd)
        guardar(p, M)
    cola.pop(0); hechos += 1
    guardar(os.path.join(D, "estado.json"), dict(est, cola=cola))
    time.sleep(1)
est["cola"] = cola
guardar(os.path.join(D, "estado.json"), est)
print("Lluvia de la zona: %d lotes hechos, %d pendientes" % (hechos, len(cola)))


# 2) entrenar: probabilidad (≥1 mm) y cantidad (en escala logarítmica)
def rasgos(e, fila, d_):
    ok = [v for v in fila if v is not None]
    med = sum(ok) / len(ok)
    x = [math.log1p(v if v is not None else med) for v in fila]
    doy = 2 * math.pi * date.fromisoformat(d_).timetuple().tm_yday / 365.25
    alt, co = e.get("alt", 100) / 100.0, min(e.get("coast", 20), 80) / 10.0
    sn = sinop(d_)
    return x + [math.log1p(med), max(x) - min(x), sum(1 for v in ok if v >= 1) / len(ok), alt, co, e["lat"], e["lon"],
                math.log1p(med) * alt, math.log1p(med) / (1 + co), math.sin(doy), math.cos(doy)] + sn + [sn[1] / (1 + co), sn[2] / (1 + co), sn[4] * alt]


OBS = por_mes(os.path.join(DR, "obs"))
PREV = por_mes(os.path.join(D, "prev"))
L = []
for i, dd in PREV.items():
    e = POS.get(i)
    if not e:
        continue
    for d_, fila in dd.items():
        o = (OBS.get(i) or {}).get(d_)
        if o and len(o) > 3 and o[3] is not None:
            L.append((d_ + "|" + i, rasgos(e, fila, d_), o[3], fila))
L.sort()
res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": hoy.isoformat(), "metrics": {}, "days": {}, "pending_batches": len(cola),
       "pairs": len(L)}
sk = sklearn()
corte = (hoy - timedelta(days=60)).isoformat()
ocultas = set(IDS[::5])
mp = ma = None
if sk and len(cola) <= 3 and len(L) >= 5000:
    ent = [x for x in L if x[0][:10] < corte]; pru = [x for x in L if x[0][:10] >= corte]
    # probabilidad de lluvia
    frac = lambda f: sum(1 for v in f if v is not None and v >= 1) / max(1, sum(1 for v in f if v is not None))
    C = lambda: sk.HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=50, l2_regularization=1.0)
    m = C(); m.fit([x[1] for x in ent], [1 if x[2] >= 1 else 0 for x in ent], sample_weight=pesos(ent))
    pp = list(m.predict_proba([x[1] for x in pru])[:, 1])
    yb = [1 if x[2] >= 1 else 0 for x in pru]
    br_ia = sum((p - y) ** 2 for p, y in zip(pp, yb)) / len(yb)
    br_mod = sum((frac(x[3]) - y) ** 2 for x, y in zip(pru, yb)) / len(yb)
    # cantidad (en mm, aprendida en log)
    R = lambda: sk.HistGradientBoostingRegressor(max_iter=250, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=50, l2_regularization=1.0)
    r = R(); r.fit([x[1] for x in ent], [math.log1p(x[2]) for x in ent], sample_weight=pesos(ent))
    pm = [max(0.0, math.expm1(v)) for v in r.predict([x[1] for x in pru])]
    mae_ia = mae(pm, [x[2] for x in pru])
    mae_mod = mae([sum(v for v in x[3] if v is not None) / max(1, sum(1 for v in x[3] if v is not None)) for x in pru], [x[2] for x in pru])
    # sitios no vistos (probabilidad)
    e2 = [x for x in ent if x[0][11:] not in ocultas]; p2 = [x for x in pru if x[0][11:] in ocultas]
    br_new = br_new_mod = None
    if len(p2) >= 300:
        m2 = C(); m2.fit([x[1] for x in e2], [1 if x[2] >= 1 else 0 for x in e2], sample_weight=pesos(e2))
        y2 = [1 if x[2] >= 1 else 0 for x in p2]
        br_new = sum((p - y) ** 2 for p, y in zip(m2.predict_proba([x[1] for x in p2])[:, 1], y2)) / len(y2)
        br_new_mod = sum((frac(x[3]) - y) ** 2 for x, y in zip(p2, y2)) / len(y2)
    res["metrics"] = {"prob": {"brier_model": round(br_mod, 3), "brier_ia": round(float(br_ia), 3), "use": bool(br_ia < br_mod),
                               "unseen_brier_model": None if br_new is None else round(br_new_mod, 3), "unseen_brier_ia": None if br_new is None else round(float(br_new), 3),
                               "rain_days": sum(yb), "test": len(yb)},
                      "amount": {"mae_model": round(mae_mod, 2), "mae_ia": round(float(mae_ia), 2), "use": bool(mae_ia < mae_mod)}}
    print("Lluvia (probabilidad): modelos %.3f → IA %.3f (Brier, menos es mejor) · sitios no vistos %s → %s" % (
        br_mod, br_ia, None if br_new is None else round(br_new_mod, 3), None if br_new is None else round(float(br_new), 3)))
    print("Lluvia (cantidad): modelos ±%.2f mm → IA ±%.2f mm" % (mae_mod, mae_ia))
    if br_ia < br_mod:
        mp = C(); mp.fit([x[1] for x in L], [1 if x[2] >= 1 else 0 for x in L], sample_weight=pesos(L))
    if mae_ia < mae_mod:
        ma = R(); ma.fit([x[1] for x in L], [math.log1p(x[2]) for x in L], sample_weight=pesos(L))
else:
    print("IA de lluvia de la zona: aprendiendo (faltan %d lotes; %d pares)" % (len(cola), len(L)))

# 3) previsión de los próximos 7 días en cada estación
if mp is not None or ma is not None:
    for g in range(0, len(IDS), 20):
        ids = IDS[g:g + 20]
        q = {"latitude": ",".join(str(POS[i]["lat"]) for i in ids), "longitude": ",".join(str(POS[i]["lon"]) for i in ids),
             "daily": "precipitation_sum", "models": ",".join(MODELOS), "timezone": "Europe/Madrid", "forecast_days": 8}
        try:
            rr = get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))
        except Exception as e:
            print("Previsión de lluvia de la zona: falló", e); continue
        for i, loc in zip(ids, rr if isinstance(rr, list) else [rr]):
            dl = loc["daily"]
            for n, d_ in enumerate(dl["time"]):
                fila = [(dl.get("precipitation_sum_" + m) or [None] * (n + 1))[n] for m in MODELOS]
                ok = [v for v in fila if v is not None]
                if len(ok) < 2:
                    continue
                x = rasgos(POS[i], fila, d_); out = {}
                if mp is not None:
                    out["p"] = [round(100 * float(mp.predict_proba([x])[0][1])), round(100 * sum(1 for v in ok if v >= 1) / len(ok))]
                if ma is not None:
                    out["mm"] = [round(max(0.0, math.expm1(float(ma.predict([x])[0]))), 1), round(sum(ok) / len(ok), 1)]
                res["days"].setdefault(d_, {})[i] = out
    print("Previsión de lluvia de la zona: %d días" % len(res["days"]))
if not res["days"] and prev_res.get("days"):
    res["days"], res["trainedOn"] = prev_res["days"], None
guardar(OUT, res)
print("IA de lluvia de la zona lista en %d s" % (time.time() - T0))
