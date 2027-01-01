#!/usr/bin/env python3
"""IA por horas de Salou para la humedad y la dirección del viento → horas_extra.json

La IA por horas ya corrige la temperatura, la fuerza del viento, las rachas y la lluvia. Aquí se añade:
- humedad de cada hora (afecta a la sensación térmica y a la niebla);
- dirección del viento de cada hora (terral o marinada; los modelos fallan a menudo el giro de la tarde).
Se aprende con lo que preveían los 4 modelos el día antes (datos/prevision_archivo.json) frente a lo medido
en Salou (media de Tarragona y Cambrils). La dirección se aprende como componentes (u, v) para no tener el
problema de 359° y 1°. Se prueba en las últimas 2 semanas; cada cosa se usa solo si mejora.
"""
import json, math, os, sys, urllib.parse, urllib.request
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import LAT, LON, MODELOS, elegir, mae, sinop, por_hora  # noqa: E402

TZ = ZoneInfo("Europe/Madrid")
ahora = datetime.now(timezone.utc)
hoy = ahora.astimezone(TZ).date().isoformat()


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


prev = cargar("horas_extra.json", {})
if prev.get("trainedOn") == hoy and prev.get("hours") and (ahora - datetime.fromisoformat(prev["updated"])).total_seconds() < 3 * 3600:
    print("Humedad y dirección del viento: hechas hace poco"); sys.exit(0)

P = cargar(os.path.join("datos", "prevision_archivo.json"), {}).get("horas", {})
HX = cargar(os.path.join("datos", "horas_meteocat.json"), {})
HU = cargar(os.path.join("datos", "horas_cambrils.json"), {})


def obs(k):
    a, b = HX.get(k), HU.get(k)
    vals = [v for v in (a, b) if v]
    if not vals:
        return None
    hum = [v["hum"] for v in vals if v.get("hum") is not None]
    uu, vv = [], []
    for v in vals:
        if v.get("wind") is not None and v.get("dir") is not None:
            uu.append(v["wind"] * math.sin(math.radians(v["dir"]))); vv.append(v["wind"] * math.cos(math.radians(v["dir"])))
    return {"hum": sum(hum) / len(hum) if hum else None, "u": sum(uu) / len(uu) if uu else None, "v": sum(vv) / len(vv) if vv else None,
            "w": math.hypot(sum(uu) / len(uu), sum(vv) / len(vv)) if uu else None}


def rasgos(e):
    t = [v for v in e["t"] if v is not None]; w = [v for v in e["w"] if v is not None]
    if len(t) < 2 or len(w) < 2:
        return None
    x = e.get("x") or [70.0, 1015.0, 0.0, 0.0, 0.0, 0.0]
    hora = int(e["loc"][11:13]); doy = date.fromisoformat(e["loc"][:10]).timetuple().tm_yday
    return [x[0], sum(t) / len(t), sum(w) / len(w), e["c"], x[4], x[5], math.sin(2 * math.pi * hora / 24), math.cos(2 * math.pi * hora / 24),
            math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + sinop(e["loc"][:10])


F = {"hum": [], "u": [], "v": []}
base = {}
for k in sorted(P):
    o = obs(k); x = rasgos(P[k]) if o else None
    if not x:
        continue
    for q in ("hum", "u", "v"):
        if o[q] is not None:
            F[q].append((k, x, o[q]))
    base[k] = (P[k]["x"][0], P[k]["x"][4], P[k]["x"][5], o)
corte = (ahora - timedelta(days=14)).strftime("%Y-%m-%dT%H:00Z")
res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": hoy, "hours": []}
fn = {}
for q in ("hum", "u", "v"):
    ent = [f for f in F[q] if f[0] < corte]; pru = [f for f in F[q] if f[0] >= corte]
    if len(ent) < 24 * 60 or len(pru) < 100:
        print("Humedad y dirección: pocos datos para", q, len(ent), len(pru)); continue
    fn[q] = elegir(ent, pru, F[q])
# humedad
if "hum" in fn:
    pru = [f for f in F["hum"] if f[0] >= corte]
    e_mod = mae([base[f[0]][0] for f in pru], [f[2] for f in pru])
    e_ia = fn["hum"][2]
    res["hum"] = {"mae_model": round(e_mod, 1), "mae_ia": round(e_ia, 1), "use": bool(e_ia < e_mod), "method": fn["hum"][1]}
    print("Humedad por horas: modelos ±%.1f %% → IA ±%.1f %%" % (e_mod, e_ia))
# dirección (solo horas con viento de verdad, ≥ 8 km/h medidos)
if "u" in fn and "v" in fn:
    def ang(a, b):
        d = abs(a - b) % 360
        return min(d, 360 - d)
    dm, di = [], []
    for k in [f[0] for f in F["u"] if f[0] >= corte]:
        b = base.get(k)
        if not b or b[3]["w"] is None or b[3]["w"] < 8 or math.hypot(b[1], b[2]) < 1:
            continue
        do = math.degrees(math.atan2(b[3]["u"], b[3]["v"])) % 360
        dmod = math.degrees(math.atan2(b[1], b[2])) % 360
        x = rasgos(P[k]); ui, vi = fn["u"][0](x), fn["v"][0](x)
        dm.append(ang(dmod, do)); di.append(ang(math.degrees(math.atan2(ui, vi)) % 360, do))
    if len(dm) >= 50:
        res["dir"] = {"mae_model": round(sum(dm) / len(dm)), "mae_ia": round(sum(di) / len(di)), "use": sum(di) < sum(dm), "hours_tested": len(dm)}
        print("Dirección del viento por horas: modelos ±%d° → IA ±%d° (%d horas con viento)" % (res["dir"]["mae_model"], res["dir"]["mae_ia"], len(dm)))
# previsión de las próximas 48 h
usa_h = res.get("hum", {}).get("use"); usa_d = res.get("dir", {}).get("use")
if usa_h or usa_d:
    vars_ = ["temperature_2m", "cloud_cover", "wind_speed_10m", "precipitation", "wind_gusts_10m", "wind_direction_10m", "relative_humidity_2m", "pressure_msl", "cape"]
    q = {"latitude": LAT, "longitude": LON, "hourly": ",".join(vars_), "models": ",".join(MODELOS), "timezone": "Europe/Madrid", "forecast_days": 3}
    try:
        req = urllib.request.Request("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q), headers={"User-Agent": "estacion-meteorologica"})
        h = json.load(urllib.request.urlopen(req, timeout=60))["hourly"]
        fut = por_hora(h, "")
        for k in sorted(fut):
            t = datetime.fromisoformat(k.replace("Z", "+00:00"))
            if t < ahora - timedelta(hours=1) or t > ahora + timedelta(hours=48):
                continue
            x = rasgos(fut[k])
            if not x:
                continue
            fila = {"t": k}
            if usa_h:
                fila["hum"] = int(round(max(5, min(100, fn["hum"][0](x)))))
            if usa_d:
                fila["dir"] = int(round(math.degrees(math.atan2(fn["u"][0](x), fn["v"][0](x))) % 360))
            res["hours"].append(fila)
        print("Humedad y dirección: %d horas previstas" % len(res["hours"]))
    except Exception as e:
        print("Humedad y dirección: previsión falló", e)
json.dump(res, open("horas_extra.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
