#!/usr/bin/env python3
"""Duelo diario en Salou: IA de Salou contra IA provincial → duelo.json.

Cada día se guarda lo que preveía cada una para ese mismo día (plazo 0) y, cuando se conoce, lo medido
(media de Tarragona y Cambrils, de verificacion.json). Con 30 días o más, si la provincial acierta igual o
mejor en máxima Y mínima, la app pasa a usar la provincial también en casa (así quedaría una sola IA).
- IA de Salou: lo que la app mostró por la mañana (verificacion.json, «m0»).
- IA provincial: previsión del modelo (verificacion.json, «p0») + la corrección provincial de las 3
  estaciones más cercanas a casa (region.json), igual que hace la app fuera de casa.
"""
import json, math, os
from datetime import datetime, timezone, timedelta

CASA = (41.0765, 1.1414)
OUT = "duelo.json"
N_MIN = 30


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def km(a, b):
    r = math.radians
    x = math.sin(r(b[0] - a[0]) / 2) ** 2 + math.cos(r(a[0])) * math.cos(r(b[0])) * math.sin(r(b[1] - a[1]) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(x))


ahora = datetime.now(timezone.utc)
from zoneinfo import ZoneInfo
hoy = ahora.astimezone(ZoneInfo("Europe/Madrid")).date().isoformat()
D = cargar(OUT, {"days": {}})
R = cargar("region.json", {})
V = cargar("verificacion.json", {}).get("days", {})

# 1) corrección provincial para hoy en casa (se guarda una vez, con la primera previsión del día)
cerca = sorted(((km(CASA, (s["lat"], s["lon"])), s["id"]) for s in R.get("stations", [])))[:3]
cerca = [c for c in cerca if c[0] <= 25]
dia = D["days"].setdefault(hoy, {})
if "prov_d" not in dia and R.get("days", {}).get(hoy) and cerca:
    acc = {"max": [0.0, 0.0], "min": [0.0, 0.0]}
    for k_, sid in cerca:
        v = R["days"][hoy].get(sid)
        if not v:
            continue
        w = 1 / max(1, k_ * k_)
        for q in acc:
            if v.get(q):
                acc[q][0] += w * (v[q][0] - v[q][1]); acc[q][1] += w
    if acc["max"][1] and acc["min"][1]:
        dia["prov_d"] = {q: round(a[0] / a[1], 2) for q, a in acc.items()}
        print("Duelo: corrección provincial de hoy en casa", dia["prov_d"])

# 2) completar con lo de la verificación (IA de Salou, modelo y medido)
for d_, x in D["days"].items():
    v = V.get(d_) or {}
    if v.get("m0") and "salou" not in x:
        x["salou"] = {"max": v["m0"].get("max"), "min": v["m0"].get("min")}
    if v.get("p0") and x.get("prov_d") and "prov" not in x:
        x["prov"] = {q: round(v["p0"][q] + x["prov_d"][q], 1) for q in ("max", "min") if v["p0"].get(q) is not None}
    if v.get("real") and d_ < hoy:
        x["real"] = {"max": v["real"].get("max"), "min": v["real"].get("min")}

# 3) resultado de los últimos 60 días
lim = (datetime.fromisoformat(hoy) - timedelta(days=60)).date().isoformat()
D["days"] = {k: v for k, v in sorted(D["days"].items()) if k >= (datetime.fromisoformat(hoy) - timedelta(days=400)).date().isoformat()}
err = {"salou": {"max": [], "min": []}, "prov": {"max": [], "min": []}}
n = 0
for d_, x in D["days"].items():
    if d_ < lim or not (x.get("real") and x.get("salou") and x.get("prov")):
        continue
    ok = all(x[a].get(q) is not None for a in ("real", "salou", "prov") for q in ("max", "min"))
    if not ok:
        continue
    n += 1
    for a in ("salou", "prov"):
        for q in ("max", "min"):
            err[a][q].append(abs(x[a][q] - x["real"][q]))
st = {"n": n}
for a in err:
    st[a] = {q: (round(sum(v) / len(v), 2) if v else None) for q, v in err[a].items()}
usar = "salou"
if n >= N_MIN and st["prov"]["max"] <= st["salou"]["max"] and st["prov"]["min"] <= st["salou"]["min"]:
    usar = "prov"
D.update({"updated": ahora.isoformat(timespec="seconds"), "stats": st, "need": N_MIN, "usar": usar})
json.dump(D, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("Duelo en Salou (%d días): IA de Salou %s · IA provincial %s → manda %s" % (n, st["salou"], st["prov"], usar))
