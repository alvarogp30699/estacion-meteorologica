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


def por_hora(h, sufijo):
    """{hora UTC 'YYYY-MM-DDTHH:00Z': {"t": [por modelo], "w": [...], "c": media nubes}} desde horas locales."""
    out = {}
    for i, t in enumerate(h["time"]):
        utc = datetime.fromisoformat(t).replace(tzinfo=TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")
        tt, ww, cc = [], [], []
        for m in MODELOS:
            a = h.get("temperature_2m" + sufijo + "_" + m); w = h.get("wind_speed_10m" + sufijo + "_" + m); c = h.get("cloud_cover" + sufijo + "_" + m)
            tt.append(a[i] if a else None); ww.append(w[i] if w else None)
            if c and c[i] is not None: cc.append(c[i])
        if sum(1 for x in tt if x is not None) >= 2:
            out[utc] = {"t": tt, "w": ww, "c": sum(cc) / len(cc) if cc else 50.0, "loc": t}
    return out


def rasgos_hora(k, e, que):
    vals = e["t"] if que == "temp" else e["w"]
    ok = [v for v in vals if v is not None]
    if len(ok) < 2:
        return None
    media = sum(ok) / len(ok)
    x = [v if v is not None else media for v in vals]
    hora = int(e["loc"][11:13]); doy = date.fromisoformat(e["loc"][:10]).timetuple().tm_yday
    wm = [v for v in e["w"] if v is not None]
    x += [e["c"], sum(wm) / len(wm) if wm else 10.0, math.sin(2 * math.pi * hora / 24), math.cos(2 * math.pi * hora / 24),
          math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)]
    return x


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
    estacion, archivo = H.get("station"), "aemet"
    reus = obs
    # máximas y mínimas de Meteocat (Tarragona, más cerca de casa): cuando haya bastantes, cada noche se
    # prueba aprender con Reus o con Tarragona y se queda la que mejor acierte lo medido en Tarragona
    td = {}
    try:
        X = json.load(open("xema.json", encoding="utf-8"))
        td = {d: v for d, v in (X.get("tdays") or {}).items() if d < loc.date().isoformat() and v.get("tmax") is not None}
        print("IA: Meteocat tiene", len(td), "días de máx/mín")
        # Salou queda entre Tarragona y Cambrils: si hay días de las dos, se usa la media como «Salou»
        try:
            O = json.load(open(os.path.join("datos", "meteocat_otras.json"), encoding="utf-8"))
            cam = (O.get("U6") or {}).get("tdays") or {}
            comunes = [d for d in td if d in cam]
            if len(comunes) >= 60:
                td = {d: {"tmax": round((td[d]["tmax"] + cam[d]["tmax"]) / 2, 1), "tmin": round((td[d]["tmin"] + cam[d]["tmin"]) / 2, 1)} for d in comunes}
                X = dict(X, station="Salou (media de Tarragona y Cambrils)")
                print("IA: se usa la media de Tarragona y Cambrils (", len(td), "días )")
            else:
                print("IA: Cambrils tiene", len(cam), "días en común con Tarragona; hacen falta 60 para usar la media")
        except Exception as e2:
            print("Sin Cambrils:", e2)
    except Exception as e:
        X = {}
        print("Sin días de Meteocat:", e)

    # 1) lo que preveían los modelos el día antes, desde que hay archivo (por tramos de ~4 meses)
    ini = max(date(2025, 1, 1), min(date.fromisoformat(d) for d in obs))
    fin = loc.date() - timedelta(days=1)
    variables = [v + "_previous_day1" for v in ("temperature_2m", "cloud_cover", "wind_speed_10m")]
    prevision, prev_h = {}, {}
    a = ini
    while a <= fin:
        b = min(a + timedelta(days=120), fin)
        try:
            h = horarias("https://previous-runs-api.open-meteo.com/v1/forecast", variables,
                         {"start_date": a.isoformat(), "end_date": b.isoformat()})
            prevision.update(por_dia(h, "_previous_day1"))
            prev_h.update(por_hora(h, "_previous_day1"))
        except Exception as e:
            print("Fallo del archivo de previsiones", a, b, ":", e)
        a = b + timedelta(days=1)
    dias = sorted(d for d in prevision if d in obs)
    print("Días para aprender:", len(dias), "de", len(obs), "medidos")
    if len(dias) < 120:
        print("Pocos días para entrenar; no se genera corrección")
        return

    res = {"station": estacion, "trainedOn": loc.date().isoformat(), "n": len(dias),
           "models": [NOMBRE[m] for m in MODELOS], "metrics": {}, "days": []}
    modelos_finales = {}

    def filas_de(o, lista, que):
        fs = [(d, rasgos(d, prevision[d], que), o[d]["t" + que]) for d in lista if d in prevision and d in o]
        return [f for f in fs if f[1] is not None]

    def evaluar(f, pru):
        real = [r[2] for r in pru]
        return mae([f(r[1]) for r in pru], real)

    # ¿con qué estación se aprende? (solo se compara cuando Tarragona tiene al menos 60 días)
    dias_t = sorted(d for d in td if d in prevision)
    opciones = {"Reus": (reus, H.get("station"), "aemet")}
    if len(dias_t) >= 60:
        nt = min(PRUEBA, len(dias_t) // 3)
        prueba_t, antes_t = dias_t[-nt:], dias_t[:-nt]
        puntos = {}
        cerca = "Salou" if "media" in str(X.get("station")) else "Tarragona"
        for nombre, o in (("Reus", reus), (cerca, td)):
            if nombre != "Reus" and len(antes_t) < 90:
                continue
            ent_d = [d for d in sorted(o) if d < prueba_t[0]]
            err = 0
            for que in ("max", "min"):
                ent = filas_de(o, ent_d, que)
                if len(ent) < 60:
                    err = None
                    break
                err += evaluar(ajustar([r[1] for r in ent], [r[2] for r in ent]), filas_de(td, prueba_t, que))
            if err is not None:
                puntos[nombre] = round(err / 2, 2)
        print("IA: error medio en Tarragona (últimos", nt, "días) aprendiendo con:", puntos)
        res["compare"] = {"test_days": nt, "error": puntos, "target": X.get("station")}
        if cerca in puntos and puntos[cerca] < puntos.get("Reus", 99):
            opciones = {cerca: (td, X.get("station"), "meteocat")}
    _, (obs, estacion, archivo) = list(opciones.items())[0]
    res["station"] = estacion
    dias = sorted(d for d in prevision if d in obs)
    res["n"] = len(dias)
    # objetivo de la prueba final: lo medido en Tarragona si hay suficiente, si no la propia estación
    for que in ("max", "min"):
        filas = filas_de(obs, dias, que)
        if len(dias_t) >= 60:
            nt = min(PRUEBA, len(dias_t) // 3)
            pru = filas_de(td, dias_t[-nt:], que)
            ent = [r for r in filas if r[0] < dias_t[-nt]]
        else:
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

    # IA por horas (temperatura y viento) cuando el archivo horario tenga al menos 30 días
    horas_mod = {}
    try:
        A = json.load(open(os.path.join("datos", "horas_%s.json" % archivo), encoding="utf-8"))
    except Exception:
        A = {}
    res["hourly"] = {"pairs": 0, "need": 24 * 30}
    for que, campo in (("temp", "temp"), ("wind", "wind")):
        filas = []
        for k in sorted(A):
            if k in prev_h and A[k].get(campo) is not None:
                x = rasgos_hora(k, prev_h[k], que)
                if x is not None:
                    filas.append((k, x, A[k][campo]))
        res["hourly"]["pairs"] = max(res["hourly"]["pairs"], len(filas))
        if len(filas) < 24 * 30:
            continue
        nprueba = min(24 * 14, len(filas) // 4)
        ent, pru = filas[:-nprueba], filas[-nprueba:]
        f = ajustar([r[1] for r in ent], [r[2] for r in ent])
        real = [r[2] for r in pru]
        m_ia = mae([f(r[1]) for r in pru], real)
        crudo = {m: mae([r[1][i] for r in pru], real) for i, m in enumerate(MODELOS)}
        mejor = min(crudo, key=crudo.get)
        res["hourly"][que] = {"mae_mos": round(m_ia, 2), "mae_best": round(crudo[mejor], 2), "best": NOMBRE[mejor],
                              "test_hours": len(pru), "use": m_ia < crudo[mejor]}
        print("Horas", que, res["hourly"][que])
        if m_ia < crudo[mejor]:
            horas_mod[que] = ajustar([r[1] for r in filas], [r[2] for r in filas])

    # 2) previsión corregida para hoy y los próximos 7 días
    try:
        h = horarias("https://api.open-meteo.com/v1/forecast", ["temperature_2m", "cloud_cover", "wind_speed_10m"],
                     {"forecast_days": "8"})
        fut = por_dia(h, "")
        if horas_mod:
            futh = por_hora(h, "")
            ahora_k = ahora.strftime("%Y-%m-%dT%H:00Z")
            res["hours"] = []
            for k in sorted(futh):
                if k < ahora_k:
                    continue
                fila = {"t": k}
                for que, f in horas_mod.items():
                    x = rasgos_hora(k, futh[k], que)
                    if x is not None:
                        v = f(x)
                        fila[que] = round(max(0.0, v) if que == "wind" else v, 1)
                res["hours"].append(fila)
                if len(res["hours"]) >= 72:
                    break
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
