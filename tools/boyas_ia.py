#!/usr/bin/env python3
"""IA del mar para las otras boyas de ICATMAR (Cap de Tortosa, Somorrostro, Tordera, Cap de Creus) → boyas_ia.json

La boya de Tarragona ya tiene su IA (en mos.py). Aquí, una IA para todas las boyas juntas (cada una con su
posición): olas y temperatura del agua que da el modelo del mar frente a lo que midió cada boya.
- Medido: un año de cada boya (ERDDAP de ICATMAR), cargado por meses poco a poco; luego lo que va guardando
  boyas.py en datos/boyas_historia.json.
- Previsto: archivo del modelo del mar (Open-Meteo Marine) en cada boya y, desde ahora, la previsión de cada día
  guardada con su antelación (0, 1 y 2 días).
Se prueba con el último mes. Cada boya y cada cosa se usa solo si la IA acierta más que el modelo.
"""
import json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos import elegir, mae  # noqa: E402

T0 = time.time()
BASE = "https://hebe.icm.csic.es/erddap"
D = os.path.join("datos", "boyas_ia")
OUT = "boyas_ia.json"
BOYAS = [("TORT", "Cap de Tortosa", 40.7149, 0.9852), ("SOMO", "Somorrostro (Barcelona)", 41.3757, 2.2162),
         ("TORD", "Tordera", 41.5997, 2.7698), ("CDCR", "Cap de Creus", 42.3212, 3.3495), ("TARR", "Tarragona", 41.0763, 1.3469)]
ahora = datetime.now(timezone.utc)
os.makedirs(D, exist_ok=True)


def get(url, timeout=90):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)", "Accept": "application/json"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            if "404" in str(e) or i == 2:
                raise
            time.sleep(5 * (i + 1))


def cargar(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def guardar(p, x):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(x, f, separators=(",", ":"))


prev = cargar(OUT, {})
cargado = all(cargar(os.path.join(D, b[0] + "_obs.json"), {}).get("_relleno") for b in BOYAS)
if cargado and prev.get("trainedOn") == ahora.date().isoformat() and (ahora - datetime.fromisoformat(prev["updated"])).total_seconds() < 6 * 3600:
    print("IA del mar de las boyas: hecha hace poco"); sys.exit(0)

HIST = cargar(os.path.join("datos", "boyas_historia.json"), {})
MV = "wave_height,wave_direction,wave_period,sea_surface_temperature"

for code, nom, lat, lon in BOYAS:
    if time.time() - T0 > 300:
        print("IA del mar: se sigue cargando en la próxima ejecución"); break
    po, pp = os.path.join(D, code + "_obs.json"), os.path.join(D, code + "_prev.json")
    O, P = cargar(po, {}), cargar(pp, {})
    # 1) medido: un año, de más reciente a más antiguo, 2 meses por ejecución
    if not O.get("_relleno"):
        fin = datetime.fromisoformat(O["_hasta"] + "T00:00:00+00:00") if O.get("_hasta") else ahora
        desde = ahora - timedelta(days=365)
        try:
            for _ in range(4):
                if fin <= desde:
                    O["_relleno"] = True; break
                ini = max(desde, fin - timedelta(days=31))
                rango = "&time>=" + ini.strftime("%Y-%m-%dT%H:%M:%SZ") + "&time<" + fin.strftime("%Y-%m-%dT%H:%M:%SZ")
                for ds, vs in (("_CTD", ["time", "TEMP_CTD"]), ("_WAVE", ["time", "VHM0_WAVE", "VMDR_WAVE", "VTPK_WAVE"])):
                    try:
                        d = get(BASE + "/tabledap/BUOY_" + code + ds + ".json?" + urllib.parse.quote(",".join(vs) + rango, safe=",&=>:<"))
                    except Exception as e:
                        if "404" in str(e) or "400" in str(e):
                            continue  # esta boya no tiene ese sensor, o no hay datos ese mes
                        raise
                    cols = d["table"]["columnNames"]
                    for fila in d["table"]["rows"]:
                        f = dict(zip(cols, fila)); k = f["time"][:13]
                        if ds == "_CTD":
                            v = f.get("TEMP_CTD")
                            if v is not None and 5 < v < 32:
                                O.setdefault(k, {})["sst"] = round(v, 2)
                        else:
                            h = f.get("VHM0_WAVE")
                            if h is not None and 0 <= h < 15:
                                O.setdefault(k, {}).update({"wh": round(h, 2)})
                fin = ini; O["_hasta"] = fin.date().isoformat()
            print("Boya %s: medido cargado hasta %s%s" % (nom, O.get("_hasta"), " (completo)" if O.get("_relleno") else ""))
        except Exception as e:
            print("Boya %s: se sigue en la próxima (%s)" % (nom, e))
    # lo nuevo que va guardando boyas.py (hora local corregida allí)
    for k, v in HIST.get(code, {}).items():
        if v.get("t") is not None:
            O.setdefault(k, {})["sst"] = v["t"]
        if v.get("h") is not None:
            O.setdefault(k, {})["wh"] = v["h"]
    # Somorrostro: la temperatura a veces se va (9,9°); fuera lo que se aparte 3° de la media de su día
    dias = {}
    for k, v in O.items():
        if not k.startswith("_") and v.get("sst") is not None:
            dias.setdefault(k[:10], []).append(v["sst"])
    for k, v in O.items():
        if not k.startswith("_") and v.get("sst") is not None:
            l = sorted(dias[k[:10]])
            if abs(v["sst"] - l[len(l) // 2]) > 3:
                del v["sst"]
    guardar(po, O)
    # 2) previsto: archivo del modelo (una vez) y la previsión de hoy con su antelación
    try:
        if not P.get("_relleno"):
            q = {"latitude": lat, "longitude": lon, "hourly": MV, "start_date": (ahora - timedelta(days=366)).date().isoformat(),
                 "end_date": (ahora - timedelta(days=1)).date().isoformat(), "timezone": "UTC", "cell_selection": "sea"}
            h = get("https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode(q))["hourly"]
            for i, t in enumerate(h["time"]):
                f = {"wh": h["wave_height"][i], "wdir": h["wave_direction"][i], "wper": h["wave_period"][i], "sst": h["sea_surface_temperature"][i]}
                f = {a: b for a, b in f.items() if b is not None}
                if f:
                    P.setdefault(t[:13], {}).setdefault("d0", f)
            P["_relleno"] = True
        if P.get("_hoy") != ahora.date().isoformat():
            q = {"latitude": lat, "longitude": lon, "hourly": MV, "forecast_days": 4, "timezone": "UTC", "cell_selection": "sea"}
            h = get("https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode(q))["hourly"]
            for i, t in enumerate(h["time"]):
                lead = (datetime.fromisoformat(t).date() - ahora.date()).days
                if 0 <= lead <= 2:
                    f = {"wh": h["wave_height"][i], "wdir": h["wave_direction"][i], "wper": h["wave_period"][i], "sst": h["sea_surface_temperature"][i]}
                    P.setdefault(t[:13], {})["d%d" % lead] = {a: b for a, b in f.items() if b is not None}
            P["_hoy"] = ahora.date().isoformat()
        lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H")
        P = {k: v for k, v in sorted(P.items()) if k.startswith("_") or k >= lim}
        guardar(pp, P)
    except Exception as e:
        print("Previsión del mar en", nom, "falló:", e)


def rasgos(code, k, f, lead, var):
    t = datetime.fromisoformat(k + ":00+00:00"); doy = t.timetuple().tm_yday
    x = [f[var], lead, math.sin(2 * math.pi * t.hour / 24), math.cos(2 * math.pi * t.hour / 24),
         math.sin(2 * math.pi * doy / 365.25), math.cos(2 * math.pi * doy / 365.25)] + [1.0 if code == b[0] else 0.0 for b in BOYAS]
    if var == "wh":
        dr = f.get("wdir")
        x += [math.sin(math.radians(dr)) if dr is not None else 0.0, math.cos(math.radians(dr)) if dr is not None else 0.0, f.get("wper") or 4.0]
    return x


res = {"updated": ahora.isoformat(timespec="seconds"), "trainedOn": ahora.date().isoformat(), "buoys": {}, "hours": {}}
corte = (ahora - timedelta(days=30)).strftime("%Y-%m-%dT%H")
datos = {b[0]: (cargar(os.path.join(D, b[0] + "_obs.json"), {}), cargar(os.path.join(D, b[0] + "_prev.json"), {})) for b in BOYAS}
fns = {}
for var in ("wh", "sst"):
    filas = []
    for code, (O, P) in datos.items():
        for k, o in O.items():
            if k.startswith("_") or o.get(var) is None or k not in P:
                continue
            for lead in (0, 1, 2):
                f = P[k].get("d%d" % lead)
                if f and f.get(var) is not None:
                    filas.append((k, rasgos(code, k, f, lead, var), o[var], code))
    ent = [r[:3] for r in filas if r[0] < corte]; pru = [r[:3] for r in filas if r[0] >= corte]
    if len(ent) < 2000 or len(pru) < 200:
        print("IA del mar (%s): pocos datos todavía (%d para aprender, %d para probar)" % (var, len(ent), len(pru))); continue
    fn, metodo, e_all, _ = elegir(ent, pru, [r[:3] for r in filas])
    fns[var] = fn
    # acierto por boya en el último mes (la IA se aplica solo en las boyas donde mejora)
    mf = elegir(ent, pru, ent)[0]  # modelo sin el último mes, para probar honestamente
    for code, nom, _, _ in BOYAS:
        pr = [r for r in filas if r[3] == code and r[0] >= corte]
        if len(pr) < 48:
            continue
        e_m = mae([r[1][0] for r in pr], [r[2] for r in pr]); e_i = mae([mf(r[1]) for r in pr], [r[2] for r in pr])
        res["buoys"].setdefault(code, {"name": nom})[var] = {"mae_model": round(e_m, 2), "mae_ia": round(e_i, 2), "use": bool(e_i < e_m), "hours": len(pr)}
        print("Mar %s · %s: modelo ±%.2f → IA ±%.2f%s" % (nom, "olas (m)" if var == "wh" else "agua (°)", e_m, e_i, "" if e_i < e_m else " (no se usa)"))
# previsión corregida de las próximas 72 h en las boyas donde mejora
ak = ahora.strftime("%Y-%m-%dT%H")
for code, (O, P) in datos.items():
    usa = [v for v in fns if res["buoys"].get(code, {}).get(v, {}).get("use")]
    if not usa or code == "TARR":
        continue
    hs = []
    for k in sorted(x for x in P if not x.startswith("_") and x >= ak)[:72]:
        f = P[k].get("d0") or P[k].get("d1") or P[k].get("d2")
        if not f:
            continue
        lead = 0 if "d0" in P[k] else (1 if "d1" in P[k] else 2)
        fila = {"t": k + ":00Z"}
        for v in usa:
            if f.get(v) is not None:
                fila[v] = round(max(0.0, fns[v](rasgos(code, k, f, lead, v))), 2)
        hs.append(fila)
    res["hours"][code] = hs
guardar(OUT, res)
