#!/usr/bin/env python3
"""Mínima de esta noche con lo medido por la tarde → noche.json (Salou) y noche_region.json (Cataluña).

La mínima es lo que peor se prevé. Por la tarde-noche (20–23 h) lo medido dice mucho de cuánto bajará:
la temperatura y la humedad que ya hay, y a qué hora se mide. La IA aprende, con la historia, cómo corregir
la mínima de mañana que dan los modelos a partir de lo que se mide a esa hora.
- Salou: media de Tarragona y Cambrils (temperatura, humedad y viento) + lo que preveían los 4 modelos.
- Cataluña: cada estación (temperatura a esa hora) + lo que preveían los modelos en ella.
Se prueba con los últimos 60 días; solo se usa si acierta más que la IA normal de la mínima.
Solo calcula entre las 20 y las 23:59 (hora local); el resto del día no hace nada.
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import MODELOS, LAT, LON, elegir, mae, sinop, sklearn, pesos  # noqa: E402

TZ = ZoneInfo("Europe/Madrid")
HORAS = [20, 21, 22, 23]


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def utc_de(d_, h):
    return datetime(*map(int, d_.split("-")), h, tzinfo=TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:
            if i == 2:
                raise
            time.sleep(8 * (i + 1))


ahora = datetime.now(timezone.utc)
loc = ahora.astimezone(TZ)
hoy, manana = loc.date().isoformat(), (loc.date() + timedelta(days=1)).isoformat()
if loc.hour < 20 and os.environ.get("NOCHE_FORZAR") != "1":
    print("Mínima de la noche: se calcula a partir de las 20 h"); sys.exit(0)
E = {s["id"]: s for s in cargar("estaciones.json", {}).get("stations", [])}


def lectura(s):
    """lectura actual de una estación si es de esta tarde-noche (20–23 h locales y de menos de 50 min)"""
    if not s or s.get("temp") is None or not s.get("t"):
        return None
    t = datetime.fromisoformat(s["t"].replace("Z", "+00:00"))
    tl = t.astimezone(TZ)
    if (ahora - t).total_seconds() > 3000 or tl.date().isoformat() != hoy or tl.hour not in HORAS:
        return None
    return tl.hour


# ------------------------------------------------------------- Salou
def salou():
    X = cargar(os.path.join("datos", "dias_xema.json"), {})
    HX = cargar(os.path.join("datos", "horas_meteocat.json"), {})
    HU = cargar(os.path.join("datos", "horas_cambrils.json"), {})
    P = cargar(os.path.join("datos", "prevision_archivo.json"), {}).get("dias", {})
    def real_min(d_):
        a, b = (X.get("XE") or {}).get(d_), (X.get("U6") or {}).get(d_)
        if a and b and a.get("tmin") is not None and b.get("tmin") is not None:
            return (a["tmin"] + b["tmin"]) / 2
        return None
    def rasgos(T, RH, W, H, mins, nub, d1, baja=0.0):
        ok = [v for v in mins if v is not None]
        med = sum(ok) / len(ok)
        mins = [med if v is None else v for v in mins]
        td = T - (100 - RH) / 5.0  # punto de rocío aproximado
        doy = 2 * math.pi * date.fromisoformat(d1).timetuple().tm_yday / 365.25
        # «baja»: cuánto ha bajado la temperatura en las 2 últimas horas (ritmo de enfriamiento: cielo despejado y calma enfrían rápido)
        return mins + [med, T, RH, W, td, T - med, td - med, H, nub, nub * (T - med), baja, baja * (T - med), W * (T - med), math.sin(doy), math.cos(doy)] + sinop(d1)
    F = []
    for d_ in sorted(P):
        d1 = (date.fromisoformat(d_) + timedelta(days=1)).isoformat()
        y = real_min(d1); pm = P.get(d1)
        if y is None or not pm:
            continue
        mins = [(pm.get(m) or {}).get("min") for m in MODELOS]
        if sum(v is not None for v in mins) < 2:
            continue
        nubs = [(pm.get(m) or {}).get("nub") for m in MODELOS if (pm.get(m) or {}).get("nub") is not None]
        for H in HORAS:
            k = utc_de(d_, H); a, b = HX.get(k), HU.get(k)
            if not a or not b or None in (a.get("temp"), b.get("temp"), a.get("hum"), b.get("hum")):
                continue
            T, RH = (a["temp"] + b["temp"]) / 2, (a["hum"] + b["hum"]) / 2
            W = ((a.get("wind") or 0) + (b.get("wind") or 0)) / 2
            k2 = utc_de(d_, H - 2); a2, b2 = HX.get(k2) or {}, HU.get(k2) or {}
            baja = ((a2.get("temp") + b2.get("temp")) / 2 - T) if a2.get("temp") is not None and b2.get("temp") is not None else 0.0
            F.append((d1 + "|%02d" % H, rasgos(T, RH, W, H, mins, sum(nubs) / len(nubs) if nubs else 50.0, d1, baja), y, sum(v for v in mins if v is not None) / sum(1 for v in mins if v is not None)))
    corte = (loc.date() - timedelta(days=60)).isoformat()
    ent = [f for f in F if f[0][:10] < corte]; pru = [f for f in F if f[0][:10] >= corte]
    if len(ent) < 300 or len(pru) < 60:
        print("Mínima de la noche (Salou): pocos datos (%d/%d)" % (len(ent), len(pru))); return None
    fn, metodo, e_ia, _ = elegir(ent, pru, F)
    e_mod = mae([f[3] for f in pru], [f[2] for f in pru])
    mos = cargar("mos.json", {})
    e_mos = (((mos.get("metrics") or {}).get("min")) or {}).get("mae_mos") or e_mod
    usa = e_ia < min(e_mod, e_mos)
    res = {"updated": ahora.isoformat(timespec="seconds"), "date": manana, "mae_ia": round(e_ia, 2), "mae_model": round(e_mod, 2),
           "mae_mos": e_mos, "use": bool(usa), "method": metodo, "test": len(pru)}
    print("Mínima de la noche (Salou): modelos ±%.2f · IA de la mínima ±%.2f → con lo medido ±%.2f (%s)%s" % (e_mod, e_mos, e_ia, metodo, "" if usa else " (no se usa)"))
    # «apilada»: la IA de la noche corrige la mínima que ya da la IA normal (archivo de verificación: lo que predijo
    # la app el día antes). Es la forma de mejorarla de verdad; se activa sola cuando hay días suficientes.
    VD = cargar("verificacion.json", {}).get("days", {})
    S = [(f[0], f[1] + [VD[f[0][:10]]["m1"]["min"], f[1][4] - VD[f[0][:10]]["m1"]["min"]], f[2], VD[f[0][:10]]["m1"]["min"]) for f in F
         if (VD.get(f[0][:10]) or {}).get("m1", {}).get("min") is not None]
    corte_s = (loc.date() - timedelta(days=21)).isoformat()
    ent_s = [f for f in S if f[0][:10] < corte_s]; pru_s = [f for f in S if f[0][:10] >= corte_s]
    res["stack"] = {"days": len({f[0][:10] for f in S})}
    if len(ent_s) >= 120 and len(pru_s) >= 40:
        fs, _, e_s, _ = elegir(ent_s, pru_s, S)
        e_app = mae([f[3] for f in pru_s], [f[2] for f in pru_s])
        res["stack"].update({"mae_ia": round(e_s, 2), "mae_app": round(e_app, 2), "use": bool(e_s < e_app)})
        print("Mínima de la noche apilada (Salou): la app ±%.2f → con lo medido ±%.2f" % (e_app, e_s))
        if e_s < e_app:
            fn = lambda x, _f=fs: _f(x)
            res["use"] = True; res["mae_ia"] = round(e_s, 2); res["stacked"] = True
    else:
        print("Mínima de la noche apilada (Salou): aprendiendo (%d días con la previsión de la app guardada; hacen falta ~40)" % res["stack"]["days"])
    # ahora: lectura de esta noche en Tarragona y Cambrils
    hx, hu = lectura(E.get("XE")), lectura(E.get("U6"))
    if hx is None or hu is None:
        print("Mínima de la noche (Salou): sin lecturas recientes de Tarragona y Cambrils"); return res
    a, b = E["XE"], E["U6"]
    T, RH = (a["temp"] + b["temp"]) / 2, ((a.get("hum") or 70) + (b.get("hum") or 70)) / 2
    W = ((a.get("wind") or 0) + (b.get("wind") or 0)) / 2
    try:
        q = {"latitude": LAT, "longitude": LON, "daily": "temperature_2m_min,cloud_cover_mean", "models": ",".join(MODELOS),
             "timezone": "Europe/Madrid", "forecast_days": 2}
        dl = get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q))["daily"]
        n = dl["time"].index(manana)
        mins = [(dl.get("temperature_2m_min_" + m) or [None] * 2)[n] for m in MODELOS]
        nubs = [v for v in ((dl.get("cloud_cover_mean_" + m) or [None] * 2)[n] for m in MODELOS) if v is not None]
        k2 = utc_de(hoy, max(hx, hu) - 2); a2, b2 = HX.get(k2) or {}, HU.get(k2) or {}
        baja = ((a2.get("temp") + b2.get("temp")) / 2 - T) if a2.get("temp") is not None and b2.get("temp") is not None else 0.0
        x = rasgos(T, RH, W, max(hx, hu), mins, sum(nubs) / len(nubs) if nubs else 50.0, manana, baja)
        if res.get("stacked"):
            ia_min = next((dd["min"] for dd in cargar("mos.json", {}).get("days", []) if dd.get("date") == manana), None)
            if ia_min is None:
                print("Mínima de la noche (Salou): falta la mínima de la IA normal"); return res
            x = x + [ia_min, x[4] - ia_min]
        res["min"] = round(fn(x), 1); res["obs_t"] = round(T, 1); res["hour"] = max(hx, hu)
        print("Mínima de esta noche en Salou: %.1f° (medido ahora %.1f° a las %d h)" % (res["min"], T, res["hour"]))
    except Exception as e:
        print("Mínima de la noche (Salou): previsión falló", e)
    return res


# ------------------------------------------------------------- Cataluña (cada estación)
def region():
    ests = {e["id"]: e for e in cargar(os.path.join("datos", "region_cat", "estaciones.json"), [])}
    OBS, PREV = {}, {}
    for carp, dest in ((os.path.join("datos", "region_cat", "obs"), OBS), (os.path.join("datos", "region_cat", "prev"), PREV)):
        for f in sorted(os.listdir(carp)) if os.path.isdir(carp) else []:
            for k, v in cargar(os.path.join(carp, f), {}).items():
                dest.setdefault(k, {}).update(v)
    HO = os.path.join("datos", "region_h_cat", "obs")
    horas = {f[:10]: cargar(os.path.join(HO, f), {}) for f in sorted(os.listdir(HO))} if os.path.isdir(HO) else {}
    def rasgos(e, T, H, fila, d1, RH=None, W=None, baja=None):
        mins = [fila[m][1] for m in MODELOS if m in fila and fila[m][1] is not None]
        if len(mins) < 2:
            return None, None
        med = sum(mins) / len(mins)
        alt, co = e.get("alt", 100) / 100.0, min(e.get("coast", 20), 80) / 10.0
        doy = 2 * math.pi * date.fromisoformat(d1).timetuple().tm_yday / 365.25
        sn = sinop(d1)
        rh = 70.0 if RH is None else RH; w = 8.0 if W is None else W; bj = 0.0 if baja is None else baja
        td = T - (100 - rh) / 5.0
        return [med, T, T - med, H, (T - med) * alt, (T - med) / (1 + co), alt, co, e["lat"], e["lon"], math.sin(doy), math.cos(doy),
                rh, w, td - med, bj, bj * (T - med), w * (T - med), 1.0 if RH is None else 0.0] + sn, med
    L = []
    for d_, dia in horas.items():
        d1 = (date.fromisoformat(d_) + timedelta(days=1)).isoformat()
        for i, hh in dia.items():
            e = ests.get(i); fila = (PREV.get(i) or {}).get(d1); o = (OBS.get(i) or {}).get(d1)
            if not e or not fila or not o or o[1] is None:
                continue
            for H in HORAS:
                k = utc_de(d_, H)
                v = horas.get(k[:10], {}).get(i, {}).get(k[11:13])
                if not v or v[0] is None:
                    continue
                k2 = utc_de(d_, H - 2); v2 = horas.get(k2[:10], {}).get(i, {}).get(k2[11:13])
                bj = (v2[0] - v[0]) if v2 and v2[0] is not None else None
                x, med = rasgos(e, v[0], H, fila, d1, v[3] if len(v) > 3 else None, v[1], bj)
                if x:
                    L.append((d1 + "|%02d|" % H + i, x, o[1], med))
    L.sort()
    VR = cargar(os.path.join("datos", "region_cat", "verif.json"), {})
    def ia_min(d1, i):
        m1 = ((VR.get(d1) or {}).get(i) or {}).get("m1")
        return m1[1][0] if m1 and len(m1) > 1 and m1[1] and m1[1][0] is not None else None
    LS = []
    for x in L:
        d1, i = x[0][:10], x[0].split("|")[2]
        im = ia_min(d1, i)
        if im is not None:
            LS.append((x[0], x[1] + [im, x[1][0] - im], x[2], im))
    sk = sklearn()
    corte = (loc.date() - timedelta(days=30)).isoformat()
    ent = [x for x in L if x[0][:10] < corte]; pru = [x for x in L if x[0][:10] >= corte]
    if not sk or len(ent) < 3000 or len(pru) < 500:
        print("Mínima de la noche (Cataluña): pocos datos (%d/%d)" % (len(ent), len(pru))); return None
    mk = lambda: sk.HistGradientBoostingRegressor(max_iter=250, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=40, l2_regularization=1.0)
    m = mk(); m.fit([x[1] for x in ent], [x[2] for x in ent], sample_weight=pesos(ent))
    e_ia = mae([float(v) for v in m.predict([x[1] for x in pru])], [x[2] for x in pru])
    e_mod = mae([x[3] for x in pru], [x[2] for x in pru])
    rc = cargar("region_cat.json", {})
    e_reg = (((rc.get("metrics") or {}).get("min")) or {}).get("mae_ia") or e_mod
    usa = e_ia < min(e_mod, e_reg)
    res = {"updated": ahora.isoformat(timespec="seconds"), "date": manana, "mae_ia": round(e_ia, 2), "mae_model": round(e_mod, 2),
           "mae_region": e_reg, "use": bool(usa), "stations": {}, "stack": {"days": len({x[0][:10] for x in LS})}}
    # apilada: corrige la mínima de la IA de Cataluña (lo que predijo el día antes) con lo medido esta noche
    corte_s = (loc.date() - timedelta(days=14)).isoformat()
    ent_s = [x for x in LS if x[0][:10] < corte_s]; pru_s = [x for x in LS if x[0][:10] >= corte_s]
    apilada = None
    if len(ent_s) >= 3000 and len(pru_s) >= 500:
        ms = mk(); ms.fit([x[1] for x in ent_s], [x[2] for x in ent_s], sample_weight=pesos(ent_s))
        e_s = mae([float(v) for v in ms.predict([x[1] for x in pru_s])], [x[2] for x in pru_s])
        e_app = mae([x[3] for x in pru_s], [x[2] for x in pru_s])
        res["stack"].update({"mae_ia": round(e_s, 2), "mae_app": round(e_app, 2), "use": bool(e_s < e_app)})
        print("Mínima de la noche apilada (Cataluña): IA de Cataluña ±%.2f → con lo medido ±%.2f" % (e_app, e_s))
        if e_s < e_app:
            apilada = mk(); apilada.fit([x[1] for x in LS], [x[2] for x in LS], sample_weight=pesos(LS))
            usa = True; res["use"] = True; res["mae_ia"] = round(e_s, 2); res["stacked"] = True
    else:
        print("Mínima de la noche apilada (Cataluña): aprendiendo (%d días con la previsión de la IA guardada)" % res["stack"]["days"])
    print("Mínima de la noche (Cataluña): modelos ±%.2f · IA de la mínima ±%.2f → con lo medido ±%.2f%s" % (e_mod, e_reg, e_ia, "" if usa else " (no se usa)"))
    if not usa:
        return res
    mf = apilada or mk()
    if apilada is None:
        mf.fit([x[1] for x in L], [x[2] for x in L], sample_weight=pesos(L))
    dias = (rc.get("days") or {}).get(manana) or {}
    for i, e in ests.items():
        H = lectura(E.get(i)); r_ = dias.get(i)
        if H is None or not r_ or not r_.get("min"):
            continue
        raw = r_["min"][1]  # media de los modelos (previsión actual) en la estación
        x, _ = rasgos(e, E[i]["temp"], H, {MODELOS[0]: [None, raw], MODELOS[1]: [None, raw]}, manana, E[i].get("hum"), E[i].get("wind"), None)
        if apilada is not None:
            x = x + [r_["min"][0], x[0] - r_["min"][0]]
        res["stations"][i] = [round(float(mf.predict([x])[0]), 1), round(raw, 1)]
    print("Mínima de la noche (Cataluña): %d estaciones" % len(res["stations"]))
    return res


r = salou()
if r:
    json.dump(r, open("noche.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
r2 = region()
if r2:
    json.dump(r2, open("noche_region.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
