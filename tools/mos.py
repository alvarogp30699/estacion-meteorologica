#!/usr/bin/env python3
"""Corrección estadística de la previsión (MOS, «Model Output Statistics») → mos.json

Aprende, con lo que midió la estación de AEMET (historial.json) y lo que preveían el día antes cuatro
modelos (archivo «previous runs» de Open-Meteo), cómo fallan los modelos aquí, y corrige la máxima y la
mínima de los próximos días combinando los cuatro. Se reentrena una vez al día (desde las 5:00).
Solo se usa si en la prueba con los últimos 60 días mejora al mejor modelo por separado.
Python puro (sin numpy): regresión lineal con regularización (ridge).
"""
import json, math, os, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LAT = os.environ.get("LAT", "41.0765")
LON = os.environ.get("LON", "1.1414")
TZ = ZoneInfo("Europe/Madrid")
OUT = "mos.json"
MODELOS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless", "meteofrance_seamless"]
NOMBRE = {"ecmwf_ifs025": "ECMWF (europeo)", "gfs_seamless": "GFS (EE. UU.)", "icon_seamless": "ICON (alemán)",
          "meteofrance_seamless": "Météo-France"}
PRUEBA = 60      # días finales que se reservan para comprobar si mejora
LAMBDA = 3.0     # regularización


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


def horarias(base, variables, extra):
    q = {"latitude": LAT, "longitude": LON, "hourly": ",".join(variables), "models": ",".join(MODELOS),
         "timezone": "Europe/Madrid"}
    q.update(extra)
    return get(base + "?" + urllib.parse.urlencode(q))["hourly"]


def por_dia(h, sufijo):
    """{fecha: {modelo: {"max","min","nub","vto"}}} a partir de las series horarias."""
    out = {}
    for i, t in enumerate(h["time"]):
        d = t[:10]
        for m in MODELOS:
            tt = h.get("temperature_2m" + sufijo + "_" + m)
            if not tt or tt[i] is None:
                continue
            e = out.setdefault(d, {}).setdefault(m, {"t": [], "c": [], "w": []})
            e["t"].append(tt[i])
            c = h.get("cloud_cover" + sufijo + "_" + m); w = h.get("wind_speed_10m" + sufijo + "_" + m)
            if c and c[i] is not None: e["c"].append(c[i])
            if w and w[i] is not None: e["w"].append(w[i])
    res = {}
    for d, ms in out.items():
        for m, e in ms.items():
            if len(e["t"]) >= 20:
                res.setdefault(d, {})[m] = {"max": max(e["t"]), "min": min(e["t"]),
                                            "nub": sum(e["c"]) / len(e["c"]) if e["c"] else None,
                                            "vto": sum(e["w"]) / len(e["w"]) if e["w"] else None}
    return res


def rasgos(d, dia, que):
    """Vector de entrada: valor de cada modelo (si falta, la media de los demás), nubes, viento y época del año."""
    vals = {m: dia[m][que] for m in MODELOS if m in dia}
    if len(vals) < 2:
        return None
    media = sum(vals.values()) / len(vals)
    x = [vals.get(m, media) for m in MODELOS]
    nubs = [dia[m]["nub"] for m in dia if dia[m]["nub"] is not None]
    vtos = [dia[m]["vto"] for m in dia if dia[m]["vto"] is not None]
    doy = date.fromisoformat(d).timetuple().tm_yday
    x += [sum(nubs) / len(nubs) if nubs else 50.0, sum(vtos) / len(vtos) if vtos else 10.0,
          math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)]
    return x


def ajustar(X, y):
    """Ridge con variables tipificadas; devuelve una función de predicción."""
    n, k = len(X), len(X[0])
    mu = [sum(r[j] for r in X) / n for j in range(k)]
    sd = [max(1e-6, math.sqrt(sum((r[j] - mu[j]) ** 2 for r in X) / n)) for j in range(k)]
    Z = [[(r[j] - mu[j]) / sd[j] for j in range(k)] for r in X]
    ym = sum(y) / n
    A = [[sum(Z[i][a] * Z[i][b] for i in range(n)) + (LAMBDA if a == b else 0) for b in range(k)] for a in range(k)]
    v = [sum(Z[i][a] * (y[i] - ym) for i in range(n)) for a in range(k)]
    # eliminación de Gauss
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(A[r][c]))
        A[c], A[p] = A[p], A[c]; v[c], v[p] = v[p], v[c]
        for r in range(c + 1, k):
            f = A[r][c] / A[c][c]
            for cc in range(c, k):
                A[r][cc] -= f * A[c][cc]
            v[r] -= f * v[c]
    w = [0.0] * k
    for c in range(k - 1, -1, -1):
        w[c] = (v[c] - sum(A[c][cc] * w[cc] for cc in range(c + 1, k))) / A[c][c]
    return lambda x: ym + sum(w[j] * (x[j] - mu[j]) / sd[j] for j in range(k))


def mae(a, b):
    return sum(abs(p - q) for p, q in zip(a, b)) / len(a)


def main():
    ahora = datetime.now(timezone.utc)
    loc = ahora.astimezone(TZ)
    try:
        prev = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        prev = {}
    forzar = os.environ.get("MOS_FORZAR") == "1"
    if not forzar and prev.get("trainedOn") == loc.date().isoformat():
        print("MOS ya entrenado hoy")
        return
    if not forzar and loc.hour < 5:
        print("MOS: se entrena a partir de las 5:00")
        return

    H = json.load(open("historial.json", encoding="utf-8"))
    obs = {d: v for d, v in H["days"].items()
           if v.get("tmax") is not None and v.get("tmin") is not None and (v.get("src") == "aemet" or (v.get("n") or 0) >= 22)}

    # 1) lo que preveían los modelos el día antes, desde que hay archivo (por tramos de ~4 meses)
    ini = max(date(2025, 1, 1), min(date.fromisoformat(d) for d in obs))
    fin = loc.date() - timedelta(days=1)
    variables = [v + "_previous_day1" for v in ("temperature_2m", "cloud_cover", "wind_speed_10m")]
    prevision = {}
    a = ini
    while a <= fin:
        b = min(a + timedelta(days=120), fin)
        try:
            h = horarias("https://previous-runs-api.open-meteo.com/v1/forecast", variables,
                         {"start_date": a.isoformat(), "end_date": b.isoformat()})
            prevision.update(por_dia(h, "_previous_day1"))
        except Exception as e:
            print("Fallo del archivo de previsiones", a, b, ":", e)
        a = b + timedelta(days=1)
    dias = sorted(d for d in prevision if d in obs)
    print("Días para aprender:", len(dias), "de", len(obs), "medidos")
    if len(dias) < 120:
        print("Pocos días para entrenar; no se genera corrección")
        return

    res = {"station": H.get("station"), "trainedOn": loc.date().isoformat(), "n": len(dias),
           "models": [NOMBRE[m] for m in MODELOS], "metrics": {}, "days": []}
    modelos_finales = {}
    for que in ("max", "min"):
        filas = [(d, rasgos(d, prevision[d], que), obs[d]["t" + que]) for d in dias]
        filas = [f for f in filas if f[1] is not None]
        ent, pru = filas[:-PRUEBA], filas[-PRUEBA:]
        f = ajustar([r[1] for r in ent], [r[2] for r in ent])
        real = [r[2] for r in pru]
        mos = [f(r[1]) for r in pru]
        crudo = {m: mae([r[1][i] for r in pru], real) for i, m in enumerate(MODELOS)}
        media = mae([sum(r[1][:len(MODELOS)]) / len(MODELOS) for r in pru], real)
        mejor = min(crudo, key=crudo.get)
        res["metrics"][que] = {"mae_mos": round(mae(mos, real), 2), "mae_best": round(crudo[mejor], 2),
                               "best": NOMBRE[mejor], "mae_mean": round(media, 2),
                               "mae_models": {NOMBRE[m]: round(v, 2) for m, v in crudo.items()},
                               "bias_mos": round(sum(p - q for p, q in zip(mos, real)) / len(real), 2),
                               "test_days": len(pru)}
        print(que, res["metrics"][que])
        modelos_finales[que] = ajustar([r[1] for r in filas], [r[2] for r in filas])  # con todos los datos
    res["use"] = all(res["metrics"][q]["mae_mos"] < res["metrics"][q]["mae_best"] for q in ("max", "min"))

    # 2) previsión corregida para hoy y los próximos 7 días
    try:
        h = horarias("https://api.open-meteo.com/v1/forecast", ["temperature_2m", "cloud_cover", "wind_speed_10m"],
                     {"forecast_days": "8"})
        fut = por_dia(h, "")
        for d in sorted(fut):
            if d < loc.date().isoformat():
                continue
            fila = {"date": d}
            for que in ("max", "min"):
                x = rasgos(d, fut[d], que)
                if x is None:
                    continue
                fila[que] = round(modelos_finales[que](x), 1)
                fila["raw_" + que] = round(sum(x[:len(MODELOS)]) / len(MODELOS), 1)
            res["days"].append(fila)
    except Exception as e:
        print("Fallo de la previsión actual:", e)
    res["updated"] = ahora.replace(microsecond=0).isoformat()
    with open(OUT, "w", encoding="utf-8") as fo:
        json.dump(res, fo, ensure_ascii=False, indent=1)
    print("MOS listo · se usa:", res["use"], "·", res["days"][:3])


if __name__ == "__main__":
    main()
