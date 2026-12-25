#!/usr/bin/env python3
"""Temperatura del agua medida en la boya de Tarragona (ICATMAR, CC-BY-4.0) → boya.json.

Si la boya no tiene datos de las últimas 36 h, se escribe sin valor y la app usa el modelo
(indicándolo). Se consulta como mucho cada 50 min.
"""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://hebe.icm.csic.es/erddap"
OUT = os.environ.get("SALIDA", "boya.json")
CADA = timedelta(minutes=int(os.environ.get("BOYA_CADA_MIN", "50")))


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.load(r)


def tabla(dataset, variables, desde):
    q = ",".join(variables) + "&time>=" + desde.strftime("%Y-%m-%dT%H:%M:%SZ")
    d = get(BASE + "/tabledap/" + dataset + ".json?" + urllib.parse.quote(q, safe=",&=>:"))
    cols = d["table"]["columnNames"]
    return [dict(zip(cols, fila)) for fila in d["table"]["rows"]]


def main():
    ahora = datetime.now(timezone.utc)
    try:
        prev = json.load(open(OUT, encoding="utf-8"))
        if prev.get("updated") and ahora - datetime.fromisoformat(prev["updated"]) < CADA:
            print("Boya consultada hace poco")
            return
    except Exception:
        prev = {}
    res = {"source": "Boia Tarragona (ICATMAR)", "lat": 41.0763, "lon": 1.3469, "temp": None, "time": None,
           "hours": [], "updated": ahora.replace(microsecond=0).isoformat()}
    try:
        filas = tabla("BUOY_TARR_CTD", ["time", "TEMP_CTD"], ahora - timedelta(hours=36))
        filas = [f for f in filas if f.get("TEMP_CTD") is not None and -2 < f["TEMP_CTD"] < 35]
        if filas:
            u = filas[-1]
            res["temp"], res["time"] = round(u["TEMP_CTD"], 1), u["time"]
            # una lectura por hora para el gráfico
            por_h = {}
            for f in filas:
                por_h[f["time"][:13]] = f
            res["hours"] = [{"t": f["time"], "temp": round(f["TEMP_CTD"], 2)} for f in list(por_h.values())[-36:]]
            print("Boya:", res["time"], res["temp"], "°C")
        else:
            print("La boya no tiene datos de las últimas 36 h")
    except Exception as e:
        print("Fallo al leer la boya:", e)
        if prev.get("temp") is not None:
            prev["updated"] = res["updated"]
            res = prev
    # oleaje medido por la misma boya
    try:
        filas = tabla("BUOY_TARR_WAVE", ["time", "VHM0_WAVE", "VGHS_WAVE", "VMDR_WAVE", "VTPK_WAVE"], ahora - timedelta(hours=36))
        ok = []
        for f in filas:
            h = f.get("VHM0_WAVE") if f.get("VHM0_WAVE") is not None else f.get("VGHS_WAVE")
            if h is not None and 0 <= h < 15:
                ok.append((f["time"], h, f.get("VMDR_WAVE"), f.get("VTPK_WAVE")))
        if ok:
            t, h, d, p = ok[-1]
            res.update({"wave_time": t, "wave_h": round(h, 2), "wave_dir": d, "wave_t": p})
            print("Olas boya:", t, h, "m", d, "°", p, "s")
        else:
            print("Sin oleaje reciente en la boya")
    except Exception as e:
        print("Fallo al leer el oleaje:", e)
    # descubrir otros conjuntos de la boya (oleaje, meteo) una vez
    if not prev.get("datasets"):
        try:
            s = get(BASE + "/search/index.json?page=1&itemsPerPage=50&searchFor=" + urllib.parse.quote("Tarragona"))
            cols = s["table"]["columnNames"]
            res["datasets"] = [r[cols.index("Dataset ID")] for r in s["table"]["rows"]]
            print("Conjuntos con Tarragona:", res["datasets"])
        except Exception as e:
            print("Búsqueda de conjuntos falló:", e)
    else:
        res["datasets"] = prev["datasets"]
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
