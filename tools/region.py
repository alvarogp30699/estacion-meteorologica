#!/usr/bin/env python3
"""IA de la provincia de Tarragona (fase 1): una sola IA para todas las estaciones de Meteocat de la
provincia, que aprende cómo fallan los 4 modelos en cada sitio según su altura, distancia al mar y
posición, y corrige la máxima y la mínima de cada día → region.json (la app la aplica a cualquier lugar
de la provincia que esté cerca de una estación).

Datos (todo sin clave):
- Medido: datos abiertos diarios de la XEMA (dataset 7bvh-jvq2): máxima (1001) y mínima (1002), en día UTC.
- Estaciones: metadatos de la XEMA (yqwd-vj5e) + altura de Open-Meteo.
- Previsto: archivo de previsiones de Open-Meteo (previous-runs, lo que se preveía el día anterior) de los
  mismos 4 modelos que la IA de Salou, descargado por lotes (si se llega al límite diario, sigue mañana).

Archivos en datos/region/: estaciones.json, obs/AAAA-MM.json, prev/AAAA-MM.json, estado.json.
Una vez al día (o hasta completar la descarga inicial).
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone, date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import elegir, mae, MODELOS, NOMBRE, sinop  # noqa: E402

# REGION=tarragona (fase 1) o REGION=cataluna (fase 2): mismas reglas, otra zona y otra carpeta
ZONA = os.environ.get("REGION", "tarragona")
CONF = {"tarragona": {"dir": "region", "out": "region.json", "where": "nom_provincia='Tarragona' AND nom_estat_ema='Operativa'", "lote": 10},
        "cataluna": {"dir": "region_cat", "out": "region_cat.json", "where": "nom_estat_ema='Operativa'", "lote": 20}}[ZONA]
D = os.path.join("datos", CONF["dir"])
OUT = CONF["out"]
UA = {"User-Agent": "Mozilla/5.0 (estacion-meteorologica, uso personal)"}
INICIO = date(2024, 12, 1)
VARS = ["temperature_2m", "cloud_cover", "relative_humidity_2m", "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m"]
QUE = (("max", 0), ("min", 1), ("gust", 2))
T0 = time.time()
LIMITE_S = int(os.environ.get("LIMITE_MIN", "8")) * 60
# costa de la provincia (Delta de l'Ebre → Cunit), para la distancia al mar
COSTA = [(40.52, 0.51), (40.56, 0.66), (40.62, 0.75), (40.70, 0.87), (40.79, 0.75), (40.86, 0.80), (40.93, 0.88),
         (41.00, 0.97), (41.05, 1.05), (41.07, 1.14), (41.08, 1.22), (41.11, 1.26), (41.12, 1.35), (41.15, 1.45),
         (41.18, 1.55), (41.20, 1.65), (41.23, 1.80), (41.27, 2.00), (41.38, 2.19), (41.45, 2.25), (41.54, 2.45), (41.65, 2.75),
         (41.67, 2.80), (41.72, 2.93), (41.85, 3.13), (42.12, 3.13), (42.26, 3.18), (42.29, 3.28), (42.43, 3.16)]


def leer(url, t=120):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=t) as r:
        return json.load(r)


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, o):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, separators=(",", ":"))


def km(a, b):
    r = math.radians
    x = math.sin(r(b[0] - a[0]) / 2) ** 2 + math.cos(r(a[0])) * math.cos(r(b[0])) * math.sin(r(b[1] - a[1]) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(x))


def costa_km(lat, lon):
    return min(km((lat, lon), c) for c in COSTA)


def socrata(ds, p):
    return leer("https://analisi.transparenciacatalunya.cat/resource/%s.json?%s" % (ds, urllib.parse.urlencode(p)))


def por_mes(carpeta):
    """{codi: {fecha: valor}} uniendo los ficheros por mes"""
    out = {}
    if not os.path.isdir(carpeta):
        return out
    for f in sorted(os.listdir(carpeta)):
        for c, dd in cargar(os.path.join(carpeta, f), {}).items():
            out.setdefault(c, {}).update(dd)
    return out


def guardar_por_mes(carpeta, datos, solo_meses=None):
    meses = {}
    for c, dd in datos.items():
        for d_, v in dd.items():
            meses.setdefault(d_[:7], {}).setdefault(c, {})[d_] = v
    for m, v in meses.items():
        if solo_meses is None or m in solo_meses:
            guardar(os.path.join(carpeta, m + ".json"), v)


ahora = datetime.now(timezone.utc)
hoy = ahora.date()
est = cargar(os.path.join(D, "estado.json"), {})
if est.get("dia") == hoy.isoformat() and est.get("completo") and est.get("vars_v") == 2 and est.get("gust_v") == 1 and est.get("feat_v") == 5 and est.get("obs_rain_ok"):
    print("IA provincial: ya hecha hoy")
    sys.exit(0)

# ---------------------------------------------------------------- 1) estaciones
EP = os.path.join(D, "estaciones.json")
ests = cargar(EP, [])
if not ests or est.get("estaciones") != hoy.strftime("%Y-%m"):
    d = socrata("yqwd-vj5e", {"$where": CONF["where"], "$limit": 400})
    ests = [{"id": r["codi_estacio"], "name": r["nom_estacio"], "lat": float(r["latitud"]), "lon": float(r["longitud"]),
             "comarca": r.get("nom_comarca")} for r in d]
    for k0 in range(0, len(ests), 90):
        parte = ests[k0:k0 + 90]
        try:
            q = urllib.parse.urlencode({"latitude": ",".join(str(e["lat"]) for e in parte), "longitude": ",".join(str(e["lon"]) for e in parte)})
            alts = leer("https://api.open-meteo.com/v1/elevation?" + q)["elevation"]
            for e, a in zip(parte, alts):
                e["alt"] = round(a)
        except Exception as e_:
            print("Alturas: falló", e_)
    for e in ests:
        e["coast"] = round(costa_km(e["lat"], e["lon"]), 1)
    guardar(EP, ests)
    est["estaciones"] = hoy.strftime("%Y-%m")
print("Estaciones (%s):" % ZONA, len(ests))
IDS = [e["id"] for e in ests]

# ---------------------------------------------------------------- 2) medido (máx/mín diaria)
OBS = por_mes(os.path.join(D, "obs"))
desde = INICIO if not est.get("obs_ok") else hoy - timedelta(days=12)
nuevos = 0
try:
    codigos = [("1001", 0, desde), ("1002", 1, desde)]
    if not est.get("gust_code"):
        try:
            mv = socrata("4fb2-n3yi", {"$limit": 200})
            cand = [r for r in mv if "atxa" in r.get("nom_variable", "") and "direcci" not in r.get("nom_variable", "").lower()]
            cand.sort(key=lambda r: ("10 m" not in r["nom_variable"], r["codi_variable"]))
            if cand:
                est["gust_code"] = cand[0]["codi_variable"]
                print("Racha diaria: variable", cand[0]["codi_variable"], cand[0]["nom_variable"], cand[0].get("unitat"))
        except Exception as e_:
            print("Variables diarias: falló", e_)
    if est.get("gust_code"):
        codigos.append((est["gust_code"], 2, desde if est.get("obs_gust_ok") else INICIO))
    codigos.append(("1300", 3, desde if est.get("obs_rain_ok") else INICIO))  # lluvia del día (para la IA de lluvia)
    for var, pos, desde_v in codigos:
        off = 0
        while True:
            d = socrata("7bvh-jvq2", {"$select": "codi_estacio, data_lectura, valor",
                                      "$where": "codi_variable='%s' AND data_lectura >= '%sT00:00:00' AND codi_estacio in(%s)" % (var, desde_v.isoformat(), ",".join("'%s'" % i for i in IDS)),
                                      "$order": "data_lectura", "$limit": 50000, "$offset": off})
            for r in d:
                f = OBS.setdefault(r["codi_estacio"], {}).setdefault(r["data_lectura"][:10], [None, None, None, None])
                while len(f) < 4:
                    f.append(None)
                v_ = float(r["valor"])
                f[pos] = round(v_ * 3.6, 1) if pos == 2 else v_; nuevos += 1
            if len(d) < 50000:
                break
            off += 50000
    guardar_por_mes(os.path.join(D, "obs"), OBS, None if not (est.get("obs_ok") and est.get("obs_gust_ok") and est.get("obs_rain_ok")) else {desde.strftime("%Y-%m"), hoy.strftime("%Y-%m")})
    est["obs_ok"] = True
    if est.get("gust_code"):
        est["obs_gust_ok"] = True
    est["obs_rain_ok"] = True
    print("Medido: %d lecturas nuevas · %d estaciones con datos" % (nuevos, len(OBS)))
except Exception as e:
    print("Medido: falló", e)


# ---------------------------------------------------------------- 3) archivo de previsiones por lotes
def diarias(h, sufijo, n_loc):
    """lista (por estación) de {fecha: {modelo: [tmax, tmin, nubes, hr, u, v]}} desde horas UTC"""
    out = []
    for loc in range(n_loc):
        hh = h[loc]["hourly"] if isinstance(h, list) else h["hourly"]
        por = {}
        for i, t in enumerate(hh["time"]):
            dd = t[:10]
            for m in MODELOS:
                g = lambda n: (hh.get(n + sufijo + "_" + m) or [None] * (i + 1))[i]
                ta = g("temperature_2m")
                if ta is None:
                    continue
                s = por.setdefault(dd, {}).setdefault(m, {"t": [], "c": [], "h": [], "u": [], "v": [], "g": []})
                gu = g("wind_gusts_10m")
                if gu is not None:
                    s["g"].append(gu)
                s["t"].append(ta)
                for k, n in (("c", "cloud_cover"), ("h", "relative_humidity_2m")):
                    x = g(n)
                    if x is not None:
                        s[k].append(x)
                w, dr = g("wind_speed_10m"), g("wind_direction_10m")
                if w is not None and dr is not None:
                    s["u"].append(w * math.sin(math.radians(dr))); s["v"].append(w * math.cos(math.radians(dr)))
        res = {}
        for dd, mm in por.items():
            fila = {}
            for m, s in mm.items():
                if len(s["t"]) < 20:
                    continue
                med = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
                fila[m] = [round(max(s["t"]), 1), round(min(s["t"]), 1), med(s["c"]), med(s["h"]), med(s["u"]), med(s["v"]), round(max(s["g"]), 1) if s["g"] else None]
            if fila:
                res[dd] = fila
        out.append(res)
    return out


PREV = por_mes(os.path.join(D, "prev"))
cola = est.get("cola")  # lotes pendientes: [inicio, fin, [ids]]
if est.get("vars_v") != 2:  # el archivo no tenía rachas: se vuelve a descargar
    cola = None
    est["vars_v"] = 2
if cola is None:
    cola = []
    a = INICIO
    while a < hoy:
        b = min(a + timedelta(days=60), hoy - timedelta(days=1))
        for k in range(0, len(IDS), CONF["lote"]):
            cola.append([a.isoformat(), b.isoformat(), IDS[k:k + CONF["lote"]]])
        a = b + timedelta(days=1)
# cada día: lo de los últimos días para todas
if est.get("prev_dia") != hoy.isoformat():
    a = (hoy - timedelta(days=4)).isoformat()
    for k in range(0, len(IDS), 20):
        cola.insert(0, [a, (hoy - timedelta(days=1)).isoformat(), IDS[k:k + 20]])
    est["prev_dia"] = hoy.isoformat()
pos = {e["id"]: e for e in ests}
hechos, meses_tocados, fallos = 0, set(), 0
# mientras se rellena el archivo, si la IA ya se entrenó hoy no se vuelve a entrenar en cada vuelta:
# ese tiempo se dedica a descargar más lotes
try:
    _pr = json.load(open(OUT, encoding="utf-8"))
    entrenada_hoy = _pr.get("trainedOn") == hoy.isoformat() and bool(_pr.get("metrics")) and bool(_pr.get("days")) and est.get("gust_v") == 1 and est.get("feat_v") == 5
except Exception:
    entrenada_hoy = False
saltar = entrenada_hoy and len(cola) > 3
lim_s = LIMITE_S + (200 if saltar else 0)
while cola and time.time() - T0 < lim_s:
    a, b, ids = cola[0]
    q = {"latitude": ",".join(str(pos[i]["lat"]) for i in ids if i in pos), "longitude": ",".join(str(pos[i]["lon"]) for i in ids if i in pos),
         "hourly": ",".join(v + "_previous_day1" for v in VARS), "models": ",".join(MODELOS), "timezone": "GMT",
         "start_date": a, "end_date": b}
    ids = [i for i in ids if i in pos]
    try:
        h = leer("https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q), 180)
    except Exception as e:
        # un fallo de conexión suelto no para la descarga: se espera un poco y se reintenta (hasta 4 veces por vuelta)
        fallos += 1
        if fallos > 4:
            print("Archivo de previsiones: se sigue en la próxima vuelta (%s)" % e)
            break
        print("Archivo de previsiones: fallo %d, se reintenta (%s)" % (fallos, e))
        time.sleep(8)
        continue
    for i, dd in zip(ids, diarias(h, "_previous_day1", len(ids))):
        PREV.setdefault(i, {}).update(dd)
        meses_tocados.update(k[:7] for k in dd)
    cola.pop(0)
    hechos += 1
    time.sleep(1)
if meses_tocados:
    guardar_por_mes(os.path.join(D, "prev"), PREV, meses_tocados)
est["cola"] = cola
print("Archivo de previsiones: %d lotes hechos, %d pendientes" % (hechos, len(cola)))
if saltar:
    est["completo"] = False
    guardar(os.path.join(D, "estado.json"), est)
    try:
        _pr["pending_batches"] = len(cola)
        guardar(OUT, _pr)
    except Exception:
        pass
    print("IA ya entrenada hoy: esta vuelta solo descarga (%d s)" % (time.time() - T0))
    sys.exit(0)

# ---------------------------------------------------------------- 4) entrenar
EST_INFO = {e["id"]: e for e in ests}


def rachas(fila):
    """Racha máxima de cada modelo. El archivo de ECMWF no trae rachas: se rellena con la media de los otros."""
    v = [fila[m][6] if len(fila[m]) > 6 else None for m in MODELOS]
    ok = [x for x in v if x is not None]
    if len(ok) < 2:
        return None
    med = sum(ok) / len(ok)
    return [med if x is None else x for x in v]


def rasgos(e, fila, que, d_):
    j = {"max": 0, "min": 1, "gust": 6}[que]
    vals = rachas(fila) if que == "gust" else [fila[m][j] for m in MODELOS]
    med = sum(vals) / len(vals)
    otros = [fila[m] for m in MODELOS]
    cl = sum(o[2] or 0 for o in otros) / 4
    hr = sum(o[3] or 0 for o in otros) / 4
    u = sum(o[4] or 0 for o in otros) / 4
    v = sum(o[5] or 0 for o in otros) / 4
    doy = date.fromisoformat(d_).timetuple().tm_yday
    alt, co = e.get("alt", 100) / 100.0, min(e.get("coast", 20), 80) / 10.0
    # situación del día (lo que la IA de Salou ya sabía): terral (viento del NO, de tierra), levante (del E)
    # y niebla probable (humedad alta con poco viento), con más peso cuanto más cerca del mar
    terral, levante = (v - u) / 1.414, u
    vel = math.hypot(u, v)
    niebla = hr / 100.0 * max(0.0, 1 - vel / 15.0)
    cerca_mar = 1.0 / (1.0 + co)
    return vals + [med, cl, hr, u, v, alt, co, e["lat"], e["lon"], med * alt, med * co, u * co, v * co, cl * co,
                   math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25),
                   terral, levante, niebla, terral * cerca_mar, levante * cerca_mar, niebla * cerca_mar] + _sin_est(d_, cerca_mar, alt)


def _sin_est(d_, cerca_mar, alt):
    """situación sinóptica del día (igual para todas las estaciones) y su efecto según costa y altura"""
    sn = sinop(d_)
    return sn + [sn[1] * cerca_mar, sn[2] * cerca_mar, sn[3] * alt, sn[4] * alt]


res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": hoy.isoformat(), "stations": [], "metrics": {}, "pending_batches": len(cola)}
filas = {"max": [], "min": [], "gust": []}
for i, dd in PREV.items():
    e = EST_INFO.get(i)
    if not e:
        continue
    for d_, fila in dd.items():
        o = (OBS.get(i) or {}).get(d_)
        if not o or any(m not in fila for m in MODELOS):
            continue
        for que, j in QUE:
            if que == "gust" and rachas(fila) is None:
                continue
            if len(o) > j and o[j] is not None:
                filas[que].append((d_ + "|" + i, rasgos(e, fila, que, d_), o[j]))
n_dias = len({f[0][:10] for f in filas["max"]})
print("IA provincial: %d pares estación-día (%d días)" % (len(filas["max"]), n_dias))
modelos_ok = {}
if n_dias >= 120:
    corte = (hoy - timedelta(days=60)).isoformat()
    for que in ("max", "min", "gust"):
        F = sorted(filas[que])
        ent = [f for f in F if f[0][:10] < corte]
        pru = [f for f in F if f[0][:10] >= corte]
        if len(pru) < 200:
            continue
        # el mejor modelo solo (en el periodo de entrenamiento)
        errs = {m: mae([f[1][k] for f in ent], [f[2] for f in ent]) for k, m in enumerate(MODELOS) if not (que == "gust" and m.startswith("ecmwf"))}
        mejor = min(errs, key=errs.get)
        k = MODELOS.index(mejor)
        base = mae([f[1][k] for f in pru], [f[2] for f in pru])
        fn, metodo, e_ia, _ = elegir(ent, pru, F)
        # ¿sirve en sitios que no ha visto? se prueba quitando 1 de cada 5 estaciones
        ocultas = set(IDS[::5])
        ent2 = [f for f in ent if f[0][11:] not in ocultas]
        pru2 = [f for f in pru if f[0][11:] in ocultas]
        e_new = None
        if len(pru2) >= 50:
            fn2, _, e_new, _ = elegir(ent2, pru2, ent2 + [f for f in pru if f[0][11:] not in ocultas])
        base2 = mae([f[1][k] for f in pru2], [f[2] for f in pru2]) if pru2 else None
        # por estación
        por_est = {}
        for f in pru:
            s = por_est.setdefault(f[0][11:], [0, 0.0, 0.0])
            s[0] += 1; s[1] += abs(f[1][k] - f[2]); s[2] += abs(fn(f[1]) - f[2])
        mejora = sum(1 for s in por_est.values() if s[2] < s[1])
        res["metrics"][que] = {"best": NOMBRE[mejor], "mae_best": round(base, 2), "mae_ia": round(e_ia, 2), "method": metodo,
                               "unseen_mae_best": None if base2 is None else round(base2, 2), "unseen_mae_ia": None if e_new is None else round(e_new, 2),
                               "stations_better": mejora, "stations": len(por_est), "test_days": 60, "use": e_ia < base}
        # avisos propios: ¿la IA detecta los días de riesgo (racha ≥ 70 km/h, helada ≤ 0 °C) mejor que el mejor modelo?
        # se mide con el índice de éxito (aciertos / (aciertos + falsas alarmas + fallos)); el modelo de prueba es el que no ha visto esos días
        if que in ("gust", "min") and pru:
            um = 70.0 if que == "gust" else 0.0
            ev = (lambda v: v >= um) if que == "gust" else (lambda v: v <= um)
            fnp = elegir(ent, pru, ent)[0]
            def csi(pred):
                a_ = sum(1 for p_, f in zip(pred, pru) if ev(p_) and ev(f[2])); b_ = sum(1 for p_, f in zip(pred, pru) if ev(p_) and not ev(f[2]))
                c_ = sum(1 for p_, f in zip(pred, pru) if not ev(p_) and ev(f[2]))
                return (a_ / float(a_ + b_ + c_) if a_ + b_ + c_ else None), a_ + c_
            ci, n_ev = csi([fnp(f[1]) for f in pru]); cm, _ = csi([f[1][k] for f in pru])
            res["metrics"][que]["event"] = {"umbral": um, "casos": n_ev, "csi_ia": None if ci is None else round(ci, 2), "csi_model": None if cm is None else round(cm, 2),
                                            "use": bool(n_ev >= 5 and ci is not None and (cm is None or ci >= cm))}
            print("Avisos propios %s (%s): %d casos · IA %s · modelo %s" % (que, um, n_ev, ci, cm))
        # margen de 8 de cada 10 veces: la forma de los errores de la prueba, escalada al error medio honesto
        ab_ = sorted(abs(fn(f[1]) - f[2]) for f in pru); m_ab = sum(ab_) / len(ab_)
        if m_ab > 0:
            res["metrics"][que]["p80"] = round(e_ia * ab_[int(0.8 * (len(ab_) - 1))] / m_ab, 2)
        modelos_ok[que] = (fn, e_ia < base)
        for sid, s in por_est.items():
            pe = next((x for x in res["stations"] if x["id"] == sid), None)
            if pe is None:
                e = EST_INFO[sid]
                pe = {"id": sid, "name": e["name"], "lat": e["lat"], "lon": e["lon"], "alt": e.get("alt"), "coast": e.get("coast")}
                res["stations"].append(pe)
            pe[que] = [round(s[1] / s[0], 2), round(s[2] / s[0], 2)]
        print("IA provincial %s: mejor modelo %s ±%.2f → IA ±%.2f (%s) · sitios no vistos %s → %s · mejora en %d de %d estaciones"
              % (que, NOMBRE[mejor], base, e_ia, metodo, base2 and round(base2, 2), e_new and round(e_new, 2), mejora, len(por_est)))
else:
    print("IA provincial: aprendiendo (faltan días de previsiones archivadas)")

# ---------------------------------------------------------------- 5) previsión de los próximos días
if modelos_ok:  # la previsión de los próximos días se hace siempre (son pocas consultas)
    dias = {}
    for k in range(0, len(IDS), 20):
        ids = IDS[k:k + 20]
        q = {"latitude": ",".join(str(pos[i]["lat"]) for i in ids), "longitude": ",".join(str(pos[i]["lon"]) for i in ids),
             "hourly": ",".join(VARS), "models": ",".join(MODELOS), "timezone": "GMT", "forecast_days": 7}
        try:
            h = leer("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))
        except Exception as e:
            print("Previsión actual: falló", e)
            continue
        for i, dd in zip(ids, diarias(h, "", len(ids))):
            for d_, fila in dd.items():
                if d_ < hoy.isoformat() or any(m not in fila for m in MODELOS):
                    continue
                o = {}
                for que, j in (("max", 0), ("min", 1), ("gust", 6)):
                    if que not in modelos_ok or (j == 6 and rachas(fila) is None):
                        continue
                    fn, usar = modelos_ok[que]
                    crudo = sum(rachas(fila)) / 4 if j == 6 else sum(fila[m][j] for m in MODELOS) / 4
                    ia = fn(rasgos(EST_INFO[i], fila, que, d_)) if usar else crudo
                    o[que] = [round(ia, 1), round(crudo, 1)]
                dias.setdefault(d_, {})[i] = o
    res["days"] = dias
    # verificación real: se guarda lo previsto hoy (para hoy = plazo 0, mañana = plazo 1) y se compara con lo medido
    VP = os.path.join(D, "verif.json")
    V = cargar(VP, {})
    for d_, por in dias.items():
        lead = (date.fromisoformat(d_) - hoy).days
        if lead in (0, 1):
            for i, o in por.items():
                V.setdefault(d_, {}).setdefault(i, {})["m%d" % lead] = [o.get("max", [None, None]), o.get("min", [None, None]), o.get("gust", [None, None])]
    lim = (hoy - timedelta(days=120)).isoformat()
    V = {k: v for k, v in V.items() if k >= lim}
    guardar(VP, V)
    live = {}
    for lead in ("m0", "m1"):
        acc = {"max": [0, 0.0, 0.0], "min": [0, 0.0, 0.0], "gust": [0, 0.0, 0.0]}
        dias_v = set()
        for d_, por in V.items():
            if d_ >= hoy.isoformat():
                continue
            for i, o in por.items():
                ob = (OBS.get(i) or {}).get(d_)
                if not ob or lead not in o:
                    continue
                for j, que in ((0, "max"), (1, "min"), (2, "gust")):
                    pr = o[lead][j] if len(o[lead]) > j else None
                    if pr and pr[0] is not None and len(ob) > j and ob[j] is not None:
                        acc[que][0] += 1; acc[que][1] += abs(pr[0] - ob[j]); acc[que][2] += abs(pr[1] - ob[j]); dias_v.add(d_)
        live[lead] = {"days": len(dias_v)}
        for que, a_ in acc.items():
            if a_[0]:
                live[lead][que] = {"n": a_[0], "mae_ia": round(a_[1] / a_[0], 2), "mae_model": round(a_[2] / a_[0], 2)}
    res["live"] = live
    print("Verificación real de la IA provincial:", live)
    est["completo"] = not cola
    est["dia"] = hoy.isoformat()
    est["gust_v"] = 1
    est["feat_v"] = 5
guardar(os.path.join(D, "estado.json"), est)
if res["metrics"] or not os.path.exists(OUT):
    guardar(OUT, res)
print("IA provincial lista en %d s" % (time.time() - T0))
