#!/usr/bin/env python3
"""Acierto de la previsión: guarda cada día la máxima y mínima que prevé el modelo para hoy y mañana
y, cuando el día ha pasado, la compara con lo medido en la estación (historial.json) → verificacion.json."""
import json, os, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LAT = os.environ.get("LAT", "41.0765")
LON = os.environ.get("LON", "1.1414")
OUT = "verificacion.json"
TZ = ZoneInfo("Europe/Madrid")


def main():
    ahora = datetime.now(timezone.utc)
    loc = ahora.astimezone(TZ)
    hoy = loc.date()
    try:
        V = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        V = {"days": {}}
    D = V["days"]
    # 1) previsión: una vez al día, a partir de las 6:00 (la que se ve por la mañana)
    # se guarda lo previsto para hoy y los 6 días siguientes (p0…p6): así se sabe cuánto fiarse de la previsión a varios días
    if loc.hour >= 6 and V.get("ultima_prev") != hoy.isoformat():
        url = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&daily=temperature_2m_max,temperature_2m_min,"
               "precipitation_sum,precipitation_probability_max,wind_gusts_10m_max&forecast_days=7&timezone=Europe%%2FMadrid" % (LAT, LON))
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                d = json.load(r)["daily"]
            for i in range(min(7, len(d["time"]))):
                k, lead = d["time"][i], "p%d" % i
                if lead in D.get(k, {}):
                    continue
                D.setdefault(k, {})[lead] = {"max": d["temperature_2m_max"][i], "min": d["temperature_2m_min"][i],
                                             "rain": d["precipitation_sum"][i],
                                             "prob": (d.get("precipitation_probability_max") or [None] * 7)[i],
                                             "gust": (d.get("wind_gusts_10m_max") or [None] * 7)[i]}
            V["ultima_prev"] = hoy.isoformat()
            print("Previsión guardada:", D[hoy.isoformat()].get("p0"))
        except Exception as e:
            print("No se pudo guardar la previsión:", e)
    # 1b) la previsión corregida (MOS) de hoy y mañana, para medir si de verdad mejora
    try:
        M = json.load(open("mos.json", encoding="utf-8"))
        if M.get("trainedOn") == hoy.isoformat():
            for fila in M.get("days", []):
                dl = (date.fromisoformat(fila["date"]) - hoy).days
                lead = "m%d" % dl if 0 <= dl <= 6 else None
                if lead and lead not in D.get(fila["date"], {}) and fila.get("max") is not None:
                    D.setdefault(fila["date"], {})[lead] = {"max": fila["max"], "min": fila.get("min"),
                                                            "prob": fila.get("rain_prob"), "rain": fila.get("rain_mm"), "gust": fila.get("gust")}
    except Exception as e:
        print("Sin MOS:", e)
    # 2) lo medido, para los días ya terminados
    try:
        H = json.load(open("historial.json", encoding="utf-8"))
        V["station"] = H.get("station")
        for k, v in D.items():
            if k < hoy.isoformat() and k in H["days"]:
                h = H["days"][k]
                if h.get("tmax") is not None and h.get("tmin") is not None:
                    v["real"] = {"max": h["tmax"], "min": h["tmin"], "rain": h.get("rain"), "gust": h.get("gust")}
    except Exception as e:
        print("Sin historial:", e)
    # 2b) Salou: media de Tarragona y Cambrils (datos abiertos de Meteocat), que es lo que muestra la app
    try:
        DX = json.load(open(os.path.join("datos", "dias_xema.json"), encoding="utf-8"))
        xe, u6 = DX.get("XE") or {}, DX.get("U6") or {}
        n = 0
        for k, v in D.items():
            a, b = xe.get(k), u6.get(k)
            if k < hoy.isoformat() and a and b and a.get("tmax") is not None and b.get("tmax") is not None:
                m = lambda c: round((a[c] + b[c]) / 2, 1) if a.get(c) is not None and b.get(c) is not None else None
                v["real"] = {"max": m("tmax"), "min": m("tmin"), "rain": m("rain"), "gust": m("gust")}
                n += 1
        if n:
            V["station"] = "Salou (media de Tarragona y Cambrils)"
    except Exception as e:
        print("Sin datos de Salou:", e)
    # 3) resumen de los últimos 30 días
    desde = (hoy - timedelta(days=30)).isoformat()
    for lead in ["p%d" % i for i in range(7)] + ["m%d" % i for i in range(7)]:
        em, en, bm, bn = [], [], [], []
        for k, v in D.items():
            if k >= desde and lead in v and "real" in v:
                p, r = v[lead], v["real"]
                if p.get("max") is not None:
                    em.append(abs(p["max"] - r["max"])); bm.append(p["max"] - r["max"])
                if p.get("min") is not None:
                    en.append(abs(p["min"] - r["min"])); bn.append(p["min"] - r["min"])
        if em:
            V.setdefault("stats", {})[lead] = {
                "n": len(em), "mae_max": round(sum(em) / len(em), 1), "mae_min": round(sum(en) / len(en), 1),
                "bias_max": round(sum(bm) / len(bm), 1), "bias_min": round(sum(bn) / len(bn), 1),
                "ok_max": sum(1 for x in em if x <= 1.5), "ok_min": sum(1 for x in en if x <= 1.5)}
        # lluvia (acierto de la probabilidad, «Brier»: 0 perfecto) y rachas
        br, gs = [], []
        for k, v in D.items():
            if k >= desde and lead in v and "real" in v:
                p, r = v[lead], v["real"]
                if p.get("prob") is not None and r.get("rain") is not None:
                    br.append((p["prob"] / 100.0 - (1 if r["rain"] >= 1 else 0)) ** 2)
                if p.get("gust") is not None and r.get("gust") is not None:
                    gs.append(abs(p["gust"] - r["gust"]))
        if lead in V.get("stats", {}):
            if br:
                V["stats"][lead].update({"brier": round(sum(br) / len(br), 3), "n_rain": len(br)})
            if gs:
                V["stats"][lead].update({"mae_gust": round(sum(gs) / len(gs), 1), "n_gust": len(gs)})
    V["days"] = dict(sorted(D.items())[-400:])
    V["updated"] = ahora.replace(microsecond=0).isoformat()
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(V, f, ensure_ascii=False, indent=1)
    print("Resumen:", V.get("stats"))


if __name__ == "__main__":
    main()
