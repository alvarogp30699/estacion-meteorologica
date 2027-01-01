#!/usr/bin/env python3
"""IA por plazos (días 2 a 7) para la provincia de Tarragona o Cataluña → region_plazos[_cat].json

Igual que la de Salou: los modelos fallan distinto a más días vista, así que se aprende una corrección para
cada plazo con lo que preveían 2…7 días antes, en todas las estaciones a la vez (con su altura, distancia al
mar y posición) y con la situación sinóptica vista con esa antelación. Se prueba en los últimos 60 días y en
estaciones que no ha visto; solo se usa en los plazos en que mejora.

Archivo compacto por mes: {estación: {fecha: {plazo: [media máx, media mín, dispersión máx, dispersión mín]}}}
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import MODELOS, mae, sklearn, pesos  # noqa: E402
import sinoptico  # noqa: E402

TZ = ZoneInfo("Europe/Madrid")
ZONA = os.environ.get("REGION", "tarragona")
CONF = {"tarragona": ("region", "region_plazos", "region_plazos.json", date(2025, 1, 1), 10),
        "cataluna": ("region_cat", "region_plazos_cat", "region_plazos_cat.json", date(2026, 1, 1), 10)}[ZONA]
DR, D, OUT, INICIO, LOTE = os.path.join("datos", CONF[0]), os.path.join("datos", CONF[1]), CONF[2], CONF[3], CONF[4]
PLAZOS = list(range(2, 8))
T0 = time.time()
LIMITE_S = int(os.environ.get("LIMITE_MIN", "5")) * 60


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
    print("IA por plazos de la zona: ya hecha hoy")
    sys.exit(0)
ests = cargar(os.path.join(DR, "estaciones.json"), [])
if not ests:
    print("IA por plazos de la zona: faltan estaciones"); sys.exit(0)
POS = {e["id"]: e for e in ests}
IDS = [e["id"] for e in ests]

# ------------------------------------------------ 1) cola de lotes (estaciones × tramos de 75 días)
fin = hoy - timedelta(days=1)
if not est.get("cola") and est.get("hasta") != fin.isoformat():
    desde = date.fromisoformat(est["hasta"]) - timedelta(days=3) if est.get("hasta") else INICIO
    cola = []
    a_ = desde
    while a_ <= fin:
        b_ = min(a_ + timedelta(days=74), fin)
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
         "hourly": ",".join("temperature_2m_previous_day%d" % k for k in PLAZOS), "models": ",".join(MODELOS),
         "timezone": "Europe/Madrid", "start_date": a_, "end_date": b_}
    try:
        h = get("https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q), 150)
    except Exception as e:
        print("Plazos de la zona: lote falló (%s), se sigue en la próxima vuelta" % e); break
    por_m = {}
    for i, loc in zip(ids, h if isinstance(h, list) else [h]):
        hh = loc["hourly"]; acc = {}
        for n, t in enumerate(hh["time"]):
            for k in PLAZOS:
                for m in MODELOS:
                    arr = hh.get("temperature_2m_previous_day%d_%s" % (k, m))
                    if arr and arr[n] is not None:
                        acc.setdefault(t[:10], {}).setdefault(k, {}).setdefault(m, []).append(arr[n])
        for d_, pk in acc.items():
            fila = {}
            for k, mm in pk.items():
                mx = [max(v) for v in mm.values() if len(v) >= 20]; mn = [min(v) for v in mm.values() if len(v) >= 20]
                if len(mx) >= 2:
                    mxm, mnm = sum(mx) / len(mx), sum(mn) / len(mn)
                    fila[str(k)] = [round(mxm, 1), round(mnm, 1), round(math.sqrt(sum((v - mxm) ** 2 for v in mx) / len(mx)), 1),
                                    round(math.sqrt(sum((v - mnm) ** 2 for v in mn) / len(mn)), 1)]
            if fila:
                por_m.setdefault(d_[:7], {}).setdefault(i, {})[d_] = fila
    for mes, dat in por_m.items():
        p = os.path.join(D, "prev", mes + ".json")
        M = cargar(p, {})
        for i, dd in dat.items():
            M.setdefault(i, {}).update(dd)
        guardar(p, M)
    cola.pop(0); hechos += 1
    guardar(os.path.join(D, "estado.json"), dict(est, cola=cola))
    time.sleep(1)
est["cola"] = cola
guardar(os.path.join(D, "estado.json"), est)
print("Plazos de la zona: %d lotes hechos, %d pendientes" % (hechos, len(cola)))

# ------------------------------------------------ 2) entrenar una IA por plazo y variable
S = sinoptico.cargar()


def rasgos(e, f, d_, k):
    doy = 2 * math.pi * date.fromisoformat(d_).timetuple().tm_yday / 365.25
    alt, co = e.get("alt", 100) / 100.0, min(e.get("coast", 20), 80) / 10.0
    sn = sinoptico.rasgos(S, d_, k) if S else None
    sn = sn or [0.0] * sinoptico.N_RASGOS
    return [f[0], f[1], f[2], f[3], alt, co, e["lat"], e["lon"], f[0] * alt, f[1] * alt, f[1] / (1 + co),
            math.sin(doy), math.cos(doy)] + sn + [sn[3] * alt, sn[1] / (1 + co), sn[2] / (1 + co)]


OBS = por_mes(os.path.join(DR, "obs"))
PREV = por_mes(os.path.join(D, "prev"))
res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": hoy.isoformat(), "metrics": {}, "days": {}, "pending_batches": len(cola)}
sk = sklearn()
corte = (hoy - timedelta(days=60)).isoformat()
ocultas = set(IDS[::5])
modelos = {}
if sk and len(cola) <= 3:
    for k in PLAZOS:
        for j, q in enumerate(("max", "min")):
            L = []
            for i, dd in PREV.items():
                e = POS.get(i)
                if not e:
                    continue
                for d_, fila in dd.items():
                    f = fila.get(str(k)); o = (OBS.get(i) or {}).get(d_)
                    if f and o and o[j] is not None:
                        L.append((d_, i, rasgos(e, f, d_, k), o[j], f[j]))
            ent = [x for x in L if x[0] < corte]; pru = [x for x in L if x[0] >= corte]
            if len(ent) < 3000 or len(pru) < 500:
                print("Plazo %d %s: pocos datos (%d/%d)" % (k, q, len(ent), len(pru))); continue
            mk = lambda: sk.HistGradientBoostingRegressor(max_iter=250, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=40, l2_regularization=1.0)
            m = mk(); m.fit([x[2] for x in ent], [x[3] for x in ent], sample_weight=pesos(ent))
            pp_ = [float(v) for v in m.predict([x[2] for x in pru])]
            e_ia = float(mae(pp_, [x[3] for x in pru]))
            ab_ = sorted(abs(a_ - x[3]) for a_, x in zip(pp_, pru))
            p80 = ab_[int(0.8 * (len(ab_) - 1))]  # margen en el que cae 8 de cada 10 veces
            e_mod = float(mae([x[4] for x in pru], [x[3] for x in pru]))
            ent2 = [x for x in ent if x[1] not in ocultas]; pru2 = [x for x in pru if x[1] in ocultas]
            e_new = b_new = None
            if len(pru2) >= 100:
                m2 = mk(); m2.fit([x[2] for x in ent2], [x[3] for x in ent2], sample_weight=pesos(ent2))
                e_new = float(mae([float(v) for v in m2.predict([x[2] for x in pru2])], [x[3] for x in pru2]))
                b_new = float(mae([x[4] for x in pru2], [x[3] for x in pru2]))
            usa = e_ia < e_mod
            mf = mk(); mf.fit([x[2] for x in L], [x[3] for x in L], sample_weight=pesos(L))
            modelos[(k, q)] = mf if usa else None
            res["metrics"].setdefault(str(k), {})[q] = {"mae_model": round(e_mod, 2), "mae_ia": round(e_ia, 2), "use": usa, "p80": round(p80, 2),
                                                         "unseen_mae_model": None if b_new is None else round(b_new, 2),
                                                         "unseen_mae_ia": None if e_new is None else round(e_new, 2)}
            print("Plazo %d días %s: media de modelos ±%.2f → IA ±%.2f · sitios no vistos %s → %s" % (
                k, q, e_mod, e_ia, None if b_new is None else round(b_new, 2), None if e_new is None else round(e_new, 2)))
else:
    print("IA por plazos de la zona: aprendiendo (faltan %d lotes de archivo)" % len(cola))

# ------------------------------------------------ 3) previsión de los días 2 a 7 en cada estación
if any(modelos.values()):
    for g in range(0, len(IDS), 20):
        ids = IDS[g:g + 20]
        q = {"latitude": ",".join(str(POS[i]["lat"]) for i in ids), "longitude": ",".join(str(POS[i]["lon"]) for i in ids),
             "daily": "temperature_2m_max,temperature_2m_min", "models": ",".join(MODELOS), "timezone": "Europe/Madrid", "forecast_days": 8}
        try:
            r = get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))
        except Exception as e:
            print("Previsión por plazos de la zona: falló", e); continue
        for i, loc in zip(ids, r if isinstance(r, list) else [r]):
            dl = loc["daily"]
            for n, d_ in enumerate(dl["time"]):
                k = (date.fromisoformat(d_) - hoy).days
                if k not in PLAZOS:
                    continue
                mx = [v for v in ((dl.get("temperature_2m_max_" + m) or [None] * (n + 1))[n] for m in MODELOS) if v is not None]
                mn = [v for v in ((dl.get("temperature_2m_min_" + m) or [None] * (n + 1))[n] for m in MODELOS) if v is not None]
                if len(mx) < 2:
                    continue
                mxm, mnm = sum(mx) / len(mx), sum(mn) / len(mn)
                f = [mxm, mnm, math.sqrt(sum((v - mxm) ** 2 for v in mx) / len(mx)), math.sqrt(sum((v - mnm) ** 2 for v in mn) / len(mn))]
                x = rasgos(POS[i], f, d_, k); out = {}
                for j, qq in enumerate(("max", "min")):
                    mdl = modelos.get((k, qq))
                    if mdl is not None:
                        out[qq] = [round(float(mdl.predict([x])[0]), 1), round(f[j], 1)]
                if out:
                    res["days"].setdefault(d_, {})[i] = out
    print("Previsión por plazos de la zona: %d días" % len(res["days"]))
if not res["days"] and prev_res.get("days"):
    res["days"], res["trainedOn"] = prev_res["days"], None
guardar(OUT, res)
print("IA por plazos de la zona lista en %d s" % (time.time() - T0))
