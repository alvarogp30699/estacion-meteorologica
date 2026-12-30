#!/usr/bin/env python3
"""Detección automática de sensores raros → calidad.json

Aprende de lo guardado cómo se comportan normalmente las estaciones entre sí (diferencia de
temperatura Tarragona–Reus según la hora del día, lluvia de Tarragona frente a Cambrils y Reus,
temperatura del agua de la boya) y avisa cuando una se sale mucho de lo habitual varias horas seguidas.
"""
import json, math, os
from datetime import datetime, timedelta, timezone

OUT = "calidad.json"


def cargar(p, defecto):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return defecto


def main():
    ahora = datetime.now(timezone.utc)
    flags = []
    info = {}

    # 1) temperatura: Tarragona – Reus, según la hora del día (UTC), con los últimos 60 días
    A = cargar(os.path.join("datos", "horas_aemet.json"), {})
    M = cargar(os.path.join("datos", "horas_meteocat.json"), {})
    comunes = sorted(k for k in A if k in M and A[k].get("temp") is not None and M[k].get("temp") is not None)
    lim = (ahora - timedelta(days=60)).strftime("%Y-%m-%dT%H:00Z")
    recientes = comunes[-3:]
    por_h = {}
    for k in comunes:
        if k < lim or k in recientes:
            continue
        por_h.setdefault(k[11:13], []).append(M[k]["temp"] - A[k]["temp"])
    info["temp_pares"] = len(comunes)
    if len(recientes) == 3 and all(len(por_h.get(k[11:13], [])) >= 10 for k in recientes):
        zs = []
        for k in recientes:
            xs = por_h[k[11:13]]
            mu = sum(xs) / len(xs)
            sd = max(0.8, math.sqrt(sum((x - mu) ** 2 for x in xs) / len(xs)))
            zs.append(((M[k]["temp"] - A[k]["temp"]) - mu) / sd)
        info["temp_z"] = [round(z, 1) for z in zs]
        if all(abs(z) > 4 for z in zs) and (all(z > 0 for z in zs) or all(z < 0 for z in zs)):
            k = recientes[-1]
            dif = M[k]["temp"] - A[k]["temp"]
            mu = sum(por_h[k[11:13]]) / len(por_h[k[11:13]])
            flags.append("Tarragona y Reus se separan de lo habitual: %+.1f° de diferencia (lo normal a esta hora es %+.1f°). Uno de los dos termómetros puede fallar." % (dif, mu))
    else:
        info["temp_aprendiendo"] = "hacen falta ~10 días de horas comunes"

    # 1b) temperatura: Tarragona – Cambrils (2 años de datos abiertos de Meteocat), según la hora y el mes
    try:
        C = cargar(os.path.join("datos", "horas_cambrils.json"), {})
        E = cargar("estaciones.json", {})
        hist = {st["id"]: dict(map(tuple, st.get("hist") or [])) for st in E.get("stations", [])}
        mes = ahora.month
        por_hc = {}
        for k, v in M.items():
            c = C.get(k)
            if not c or v.get("temp") is None or c.get("temp") is None:
                continue
            m_ = int(k[5:7])
            if min(abs(m_ - mes), 12 - abs(m_ - mes)) > 1:  # mismo mes y los de al lado (cualquier año)
                continue
            por_hc.setdefault(k[11:13], []).append(v["temp"] - c["temp"])
        # últimas 3 horas en punto con las dos estaciones (lectura de :30 = la última de cada hora)
        xe, u6 = hist.get("XE") or {}, hist.get("U6") or {}
        rec = sorted(t for t in xe if t in u6 and t[14:16] == "30")[-3:]
        info["temp_pares_cambrils"] = sum(len(x) for x in por_hc.values())
        if len(rec) == 3 and all(len(por_hc.get(t[11:13], [])) >= 30 for t in rec):
            zs, difs = [], []
            for t in rec:
                xs = por_hc[t[11:13]]
                mu = sum(xs) / len(xs)
                sd = max(0.8, math.sqrt(sum((x - mu) ** 2 for x in xs) / len(xs)))
                d = xe[t] - u6[t]
                difs.append((d, mu))
                zs.append((d - mu) / sd)
            info["temp_z_cambrils"] = [round(z, 1) for z in zs]
            info.pop("temp_aprendiendo", None)
            if all(abs(z) > 4 for z in zs) and (all(z > 0 for z in zs) or all(z < 0 for z in zs)):
                d, mu = difs[-1]
                flags.append("Tarragona y Cambrils se separan de lo habitual: %+.1f° de diferencia (lo normal a esta hora es %+.1f°). Uno de los dos termómetros puede fallar." % (d, mu))
    except Exception as e:
        print("Comparación con Cambrils falló:", e)

    # 2) lluvia: Tarragona frente a Cambrils y Reus (días recientes)
    X = cargar("xema.json", {})
    O = cargar(os.path.join("datos", "meteocat_otras.json"), {})
    H = cargar("historial.json", {})
    tg = X.get("days") or {}
    cam = (O.get("U6") or {}).get("tdays") or {}
    hoy = ahora.date()
    for i in range(1, 8):
        d = (hoy - timedelta(days=i)).isoformat()
        r_t = tg.get(d)
        r_c = (cam.get(d) or {}).get("rain")
        r_r = ((H.get("days") or {}).get(d) or {}).get("rain_reus")
        if r_t is not None and r_c is not None:
            if r_t < 0.2 and r_c >= 5:
                flags.append("Pluviómetro de Tarragona: 0 mm el %s mientras Cambrils recogió %.1f mm" % (d[8:] + "/" + d[5:7], r_c))
            if r_c < 0.2 and r_t >= 5:
                flags.append("Pluviómetro de Cambrils: 0 mm el %s mientras Tarragona recogió %.1f mm" % (d[8:] + "/" + d[5:7], r_t))

    # 3) boya: saltos imposibles en la temperatura del agua
    B = cargar("boya.json", {})
    hs = [h for h in B.get("hours") or [] if h.get("temp") is not None]
    for a, b in zip(hs, hs[1:]):
        if abs(b["temp"] - a["temp"]) > 1.5:
            flags.append("Boya: la temperatura del agua salta %.1f° en una hora (%s); dato dudoso" % (abs(b["temp"] - a["temp"]), b["t"][11:16]))
            break

    res = {"flags": flags[:6], "info": info, "updated": ahora.replace(microsecond=0).isoformat()}
    prev = cargar(OUT, {})
    if prev.get("flags") == res["flags"] and prev.get("info") == res["info"]:
        res["updated"] = prev.get("updated", res["updated"])
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("Calidad:", res)


if __name__ == "__main__":
    main()
