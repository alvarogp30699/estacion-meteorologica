#!/usr/bin/env python3
"""Rayos de Meteocat (red XDDE de detección de descargas eléctricas) → llamps.json

Alternativa a EUMETSAT: usa la misma clave de Meteocat que ya tienes (secreto METEOCAT_API_KEY).
Guarda los rayos de las últimas 2 horas en Cataluña y un archivo por días en datos/llamps/ para que la
IA de tormentas aprenda también con rayos reales (no solo con los METAR de los aeropuertos).
"""
import json, os, sys, urllib.request
from datetime import datetime, timedelta, timezone

KEY = os.environ.get("METEOCAT_API_KEY", "").strip()
OUT = "llamps.json"
D = os.path.join("datos", "llamps")
ahora = datetime.now(timezone.utc)
if not KEY:
    print("Rayos Meteocat: sin clave"); sys.exit(0)
try:
    prev = json.load(open(OUT, encoding="utf-8"))
    if (ahora - datetime.fromisoformat(prev["updated"])).total_seconds() < 14 * 60:
        print("Rayos Meteocat: consultados hace poco"); sys.exit(0)
except Exception:
    prev = {}


def get(url):
    req = urllib.request.Request(url, headers={"X-Api-Key": KEY, "Accept": "application/json", "User-Agent": "estacion-meteorologica"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.load(r)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


rayos, errores = [], []
for h in (2, 1, 0):
    t = ahora - timedelta(hours=h)
    url = "https://api.meteo.cat/xdde/v1/catalunya/%04d/%02d/%02d/%02d" % (t.year, t.month, t.day, t.hour)
    try:
        d = get(url)
    except Exception as e:
        errores.append(str(e)); continue
    lista = d if isinstance(d, list) else (d.get("descarregues") or d.get("llamps") or d.get("data") or [])
    if h == 2 and lista:
        print("Rayos Meteocat: ejemplo de dato:", json.dumps(lista[0], ensure_ascii=False)[:300])
    for r in lista:
        c = r.get("coordenades") or r.get("coordenada") or r
        la, lo = num(c.get("latitud") or c.get("lat")), num(c.get("longitud") or c.get("lon"))
        if la is None or lo is None:
            continue
        rayos.append({"t": (r.get("data") or "")[:19] + "Z", "lat": round(la, 4), "lon": round(lo, 4),
                      "kA": num(r.get("correntPic") or r.get("intensitat")), "nt": 1 if (r.get("nuvolTerra") or r.get("tipus") == "nt") else 0})
if errores and not rayos and len(errores) == 3:
    print("Rayos Meteocat: la API no responde o la clave no incluye rayos:", errores[0])
    sys.exit(0)
print("Rayos Meteocat: %d descargas en las últimas 2-3 horas" % len(rayos))
json.dump({"updated": ahora.isoformat(timespec="seconds"), "source": "Meteocat (XDDE)", "strikes": rayos}, open(OUT, "w", encoding="utf-8"), separators=(",", ":"))
# archivo diario (rejilla de 0,1°: cuántas descargas por hora) para la IA de tormentas
os.makedirs(D, exist_ok=True)
for r in rayos:
    if len(r["t"]) < 13:
        continue
    p = os.path.join(D, r["t"][:10] + ".json")
    try:
        A = json.load(open(p, encoding="utf-8"))
    except Exception:
        A = {}
    k = "%s|%.1f|%.1f" % (r["t"][11:13], r["lat"], r["lon"])
    A.setdefault("_vistos", [])
    clave = r["t"] + "%.3f%.3f" % (r["lat"], r["lon"])
    if clave in A["_vistos"]:
        continue
    A["_vistos"].append(clave)
    A[k] = A.get(k, 0) + 1
    json.dump(A, open(p, "w", encoding="utf-8"), separators=(",", ":"))
