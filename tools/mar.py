#!/usr/bin/env python3
"""Guarda una vez al día la previsión del mar (Open-Meteo Marine) en el punto de la boya de Tarragona,
para que la IA pueda aprender después cómo falla comparándola con lo que midió la boya.

datos/mar_prevision.json → {hora UTC: {"d0": {...}, "d1": {...}, "d2": {...}}}
d0 = previsto el mismo día, d1 = el día antes, d2 = dos días antes.
"""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LAT, LON = 41.0763, 1.3469
TZ = ZoneInfo("Europe/Madrid")
P = os.path.join("datos", "mar_prevision.json")


def main():
    ahora = datetime.now(timezone.utc)
    loc = ahora.astimezone(TZ)
    try:
        A = json.load(open(P, encoding="utf-8"))
    except Exception:
        A = {}
    if A.get("_ultima") == loc.date().isoformat() or loc.hour < 6:
        print("Mar: previsión ya guardada hoy")
        return
    q = {"latitude": LAT, "longitude": LON, "hourly": "wave_height,wave_direction,wave_period,sea_surface_temperature",
         "forecast_days": 4, "timezone": "UTC", "cell_selection": "sea"}
    try:
        with urllib.request.urlopen("https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode(q), timeout=40) as r:
            h = json.load(r)["hourly"]
    except Exception as e:
        print("Mar: fallo al descargar:", e)
        return
    hoy = loc.date()
    n = 0
    for i, t in enumerate(h["time"]):
        k = t[:13] + ":00Z"
        dia = datetime.fromisoformat(t).replace(tzinfo=timezone.utc).astimezone(TZ).date()
        lead = (dia - hoy).days
        if lead < 0 or lead > 2:
            continue
        fila = {"wh": h["wave_height"][i], "wdir": h["wave_direction"][i], "wper": h["wave_period"][i],
                "sst": h["sea_surface_temperature"][i]}
        A.setdefault(k, {})["d%d" % lead] = {a: b for a, b in fila.items() if b is not None}
        n += 1
    lim = (ahora - timedelta(days=400)).strftime("%Y-%m-%dT%H:00Z")
    A = {k: v for k, v in sorted(A.items()) if k.startswith("_") or k >= lim}
    A["_ultima"] = loc.date().isoformat()
    os.makedirs("datos", exist_ok=True)
    with open(P, "w", encoding="utf-8") as f:
        json.dump(A, f, separators=(",", ":"))
    print("Mar: guardadas", n, "horas de previsión")


if __name__ == "__main__":
    main()
