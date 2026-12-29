#!/usr/bin/env python3
"""Una sola vez: historia de un año de la boya de Tarragona (ICATMAR) y de la previsión del mar en ese
punto (Open-Meteo Marine), para que la IA del mar aprenda desde el primer día.

→ datos/horas_boya.json (sst, wh, wdir, wper por hora) y datos/mar_prevision.json (como d0).
"""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://hebe.icm.csic.es/erddap"
HB = os.path.join("datos", "horas_boya.json")
MP = os.path.join("datos", "mar_prevision.json")
LAT, LON = 41.0763, 1.3469


def get(url, timeout=90):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def cargar(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {}


ahora = datetime.now(timezone.utc)
B = cargar(HB)
M = cargar(MP)
if M.get("_relleno") and B.get("_relleno"):
    print("Historia de la boya ya cargada")
    raise SystemExit(0)
desde = ahora - timedelta(days=365)


def tabla(ds, vars_):
    q = ",".join(vars_) + "&time>=" + desde.strftime("%Y-%m-%dT%H:%M:%SZ")
    d = get(BASE + "/tabledap/" + ds + ".json?" + urllib.parse.quote(q, safe=",&=>:"))
    cols = d["table"]["columnNames"]
    return [dict(zip(cols, f)) for f in d["table"]["rows"]]


if not B.get("_relleno"):
    # por meses, de más reciente a más antiguo; si el servidor no responde se sigue en la próxima ejecución
    hecho = B.get("_hasta")  # el mes más antiguo ya cargado
    try:
        n = 0
        fin = datetime.fromisoformat(hecho + "T00:00:00+00:00") if hecho else ahora
        for _ in range(3):  # como mucho 3 meses por ejecución
            if fin <= desde:
                B["_relleno"] = True
                break
            ini = max(desde, fin - timedelta(days=31))
            for ds, vars_ in (("BUOY_TARR_CTD", ["time", "TEMP_CTD"]), ("BUOY_TARR_WAVE", ["time", "VHM0_WAVE", "VMDR_WAVE", "VTPK_WAVE"])):
                q = ",".join(vars_) + "&time>=" + ini.strftime("%Y-%m-%dT%H:%M:%SZ") + "&time<" + fin.strftime("%Y-%m-%dT%H:%M:%SZ")
                d = get(BASE + "/tabledap/" + ds + ".json?" + urllib.parse.quote(q, safe=",&=>:<"), 90)
                cols = d["table"]["columnNames"]
                for fila in d["table"]["rows"]:
                    f = dict(zip(cols, fila))
                    k = f["time"][:13] + ":00Z"
                    if ds.endswith("CTD"):
                        v = f.get("TEMP_CTD")
                        if v is not None and -2 < v < 35 and "sst" not in B.get(k, {}):
                            B.setdefault(k, {})["sst"] = round(v, 2); n += 1
                    else:
                        h = f.get("VHM0_WAVE")
                        if h is not None and 0 <= h < 15 and "wh" not in B.get(k, {}):
                            B.setdefault(k, {}).update({"wh": round(h, 2), "wdir": f.get("VMDR_WAVE"), "wper": f.get("VTPK_WAVE")}); n += 1
            fin = ini
            B["_hasta"] = fin.date().isoformat()
        print("Boya: %d datos antiguos añadidos · cargado hasta %s" % (n, B.get("_hasta")))
    except Exception as e:
        print("Historia de la boya: se sigue en la próxima ejecución (%s)" % e)
    with open(HB, "w", encoding="utf-8") as fo:
        json.dump(dict(sorted(B.items())), fo, separators=(",", ":"))

if not M.get("_relleno"):
    try:
        q = {"latitude": LAT, "longitude": LON, "hourly": "wave_height,wave_direction,wave_period,sea_surface_temperature",
             "start_date": desde.date().isoformat(), "end_date": (ahora - timedelta(days=1)).date().isoformat(),
             "timezone": "UTC", "cell_selection": "sea"}
        h = get("https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode(q))["hourly"]
        n = 0
        for i, t in enumerate(h["time"]):
            k = t[:13] + ":00Z"
            fila = {"wh": h["wave_height"][i], "wdir": h["wave_direction"][i], "wper": h["wave_period"][i], "sst": h["sea_surface_temperature"][i]}
            fila = {a: b for a, b in fila.items() if b is not None}
            if fila and "d0" not in M.get(k, {}):
                M.setdefault(k, {})["d0"] = fila; n += 1
        print("Previsión del mar: %d horas antiguas (como d0)" % n)
        M["_relleno"] = True
    except Exception as e:
        print("Historia de la previsión del mar falló:", e)
    with open(MP, "w", encoding="utf-8") as fo:
        json.dump(dict(sorted(M.items())), fo, separators=(",", ":"))
