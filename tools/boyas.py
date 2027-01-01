#!/usr/bin/env python3
"""Todas las boyas de ICATMAR en tiempo real de la costa catalana → boyas.json.

La app elige la boya más cercana a donde estés (en el Ebro, Cap de Tortosa; en Salou, Tarragona...).
Cada boya: temperatura del agua (CTD) y oleaje (WAVE) si tiene. Se consulta como mucho cada 50 min.
Boyas sin datos en 36 h se guardan sin valores (la app no las usa).
"""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://hebe.icm.csic.es/erddap"
OUT = "boyas.json"
CADA = timedelta(minutes=50)
BOYAS = [  # id, nombre, lat, lon (de los metadatos de ICATMAR)
    ("TORT", "Cap de Tortosa", 40.7149, 0.9852),
    ("TARR", "Tarragona", 41.0763, 1.3469),
    ("SOMO", "Somorrostro (Barcelona)", 41.3757, 2.2162),
    ("TORD", "Tordera", 41.5997, 2.7698),
    ("CDCR", "Cap de Creus", 42.3212, 3.3495),
]


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "estacion-meteorologica (uso personal)", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.load(r)


def variables(ds):
    d = get(BASE + "/info/" + ds + "/index.json")
    cols = d["table"]["columnNames"]
    return [r[cols.index("Variable Name")] for r in d["table"]["rows"] if r[cols.index("Row Type")] == "variable"]


def tabla(ds, vs, desde):
    q = ",".join(vs) + "&time>=" + desde.strftime("%Y-%m-%dT%H:%M:%SZ")
    d = get(BASE + "/tabledap/" + ds + ".json?" + urllib.parse.quote(q, safe=",&=>:"))
    cols = d["table"]["columnNames"]
    return [dict(zip(cols, f)) for f in d["table"]["rows"]]


def una(code, nom, lat, lon, desde, prev):
    b = {"id": code, "name": nom, "lat": lat, "lon": lon, "temp": None, "time": None}
    try:
        vs = variables("BUOY_" + code + "_CTD")
        tv = [v for v in vs if v.upper().startswith("TEMP")]
        if tv:
            fs = [f for f in tabla("BUOY_" + code + "_CTD", ["time", tv[0]], desde) if f.get(tv[0]) is not None and -2 < f[tv[0]] < 35]
            if fs:
                b["temp"], b["time"] = round(fs[-1][tv[0]], 1), fs[-1]["time"]
                # alguna boya (Somorrostro) da la hora local marcada como UTC: si viene del futuro, se corrige
                t = datetime.fromisoformat(b["time"].replace("Z", "+00:00"))
                if t > datetime.now(timezone.utc) + timedelta(minutes=10):
                    b["time"] = (t - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception as e:
        print(nom, "agua:", e)
        if prev.get("temp") is not None:
            b["temp"], b["time"] = prev["temp"], prev["time"]
    try:
        vs = variables("BUOY_" + code + "_WAVE")
        want = [v for v in ["VHM0_WAVE", "VGHS_WAVE", "VMDR_WAVE", "VTPK_WAVE"] if v in vs]
        ok = []
        for f in tabla("BUOY_" + code + "_WAVE", ["time"] + want, desde):
            h = f.get("VHM0_WAVE") if f.get("VHM0_WAVE") is not None else f.get("VGHS_WAVE")
            if h is not None and 0 <= h < 15:
                ok.append(f)
        if ok:
            f = ok[-1]
            h = f.get("VHM0_WAVE") if f.get("VHM0_WAVE") is not None else f.get("VGHS_WAVE")
            b.update({"wave_time": f["time"], "wave_h": round(h, 2), "wave_dir": f.get("VMDR_WAVE"), "wave_t": f.get("VTPK_WAVE")})
    except Exception as e:
        if "404" not in str(e):
            print(nom, "olas:", e)
        for k in ("wave_time", "wave_h", "wave_dir", "wave_t"):
            if prev.get(k) is not None:
                b[k] = prev[k]
    print("Boya", nom, b.get("time"), b.get("temp"), "° · olas", b.get("wave_h"))
    return b


def main():
    ahora = datetime.now(timezone.utc)
    try:
        prev = json.load(open(OUT, encoding="utf-8"))
        if ahora - datetime.fromisoformat(prev["updated"]) < CADA:
            print("Boyas consultadas hace poco")
            return
    except Exception:
        prev = {}
    pv = {b["id"]: b for b in prev.get("buoys", [])}
    desde = ahora - timedelta(hours=36)
    res = {"source": "ICATMAR (CC-BY-4.0)", "updated": ahora.replace(microsecond=0).isoformat(),
           "buoys": [una(c, n, la, lo, desde, pv.get(c, {})) for c, n, la, lo in BOYAS]}
    # control de calidad: el agua no cambia de golpe; una boya que se aparta más de 3° de la mediana de las demás
    # (p. ej. 9,9° en Barcelona con el resto a 14–15°) se descarta y se queda con su último dato bueno
    ts = sorted(b["temp"] for b in res["buoys"] if b.get("temp") is not None)
    for b in res["buoys"]:
        otras = [b2["temp"] for b2 in res["buoys"] if b2 is not b and b2.get("temp") is not None]
        if b.get("temp") is not None and len(otras) >= 2:
            med = sorted(otras)[len(otras) // 2]
            if abs(b["temp"] - med) > 3:
                print("Boya", b["name"], "descartada:", b["temp"], "° frente a", med, "° de las demás")
                p0 = pv.get(b["id"], {})
                ok_prev = p0.get("temp") is not None and abs(p0["temp"] - med) <= 3
                b["temp"], b["time"] = (p0["temp"], p0["time"]) if ok_prev else (None, None)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # se guarda la historia por horas de cada boya (para que la IA del mar aprenda también lejos de Tarragona)
    H = os.path.join("datos", "boyas_historia.json")
    try:
        hist = json.load(open(H, encoding="utf-8"))
    except Exception:
        hist = {}
    lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H")
    for b in res["buoys"]:
        h = hist.setdefault(b["id"], {})
        if b.get("time") and b.get("temp") is not None:
            h.setdefault(b["time"][:13], {})["t"] = b["temp"]
        if b.get("wave_time") and b.get("wave_h") is not None:
            h.setdefault(b["wave_time"][:13], {}).update({"h": b["wave_h"], "d": b.get("wave_dir"), "p": b.get("wave_t")})
        hist[b["id"]] = {k: v for k, v in sorted(h.items()) if k >= lim}
    os.makedirs("datos", exist_ok=True)
    json.dump(hist, open(H, "w", encoding="utf-8"), separators=(",", ":"))
    print("Historia de boyas:", {k: len(v) for k, v in hist.items()})


if __name__ == "__main__":
    main()
